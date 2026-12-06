"""Step budget, token budget, approval record and the pod gate. Every Runpod call is a mock; no pod starts."""

from __future__ import annotations

import datetime as dt
import json

import pytest

from scripts.guard.budget import (ApprovalRecord, BudgetExceeded, LoopBudget, PermissionDenied, PermissionGate,
                                  StepBudget, TokenBudget, tokens_from_usage)
from scripts.kronos_k1 import runpod_client as R
from scripts.kronos_k1 import watchdog as W

TODAY = dt.date.today().isoformat()


def write_approval(tmp_path, name="approval.json", **over):
    rec = {"approval_id": "t1", "approver": "owner", "approved_on": TODAY, "approved_cap_usd": 1.25, "approved_hours": 5.0,
           "estimate_usd": 1.10, "estimate_hours": 4.65, "price_per_hour_usd": 0.24, **over}
    rec = {k: v for k, v in rec.items() if v is not None}
    p = tmp_path / name
    p.write_text(json.dumps(rec), encoding="utf-8")
    return p


class FakeResp:
    def __init__(self, status, payload):
        self.status, self._p = status, payload

    def read(self):
        return json.dumps(self._p).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def client(tmp_path, pods=()):
    key = tmp_path / "key"
    key.write_text("SECRETKEY123", encoding="utf-8")
    calls = []

    def opener(req, timeout=0):
        calls.append((req.get_method(), req.full_url))
        if req.get_method() == "GET":
            return FakeResp(200, list(pods))
        if req.get_method() == "POST" and req.full_url.endswith("/pods"):
            return FakeResp(200, {"id": "newpod1"})
        return FakeResp(200, {})

    rp = R.Runpod(str(key), opener=opener, registry=R.PodRegistry(tmp_path / "pods.jsonl"))
    return rp, calls


def mutating(calls):
    return [c for c in calls if c[0] != "GET"]


# ---------- steps and tokens ----------
def test_step_budget_allows_up_to_the_limit_then_raises():
    b = StepBudget(3)
    for _ in range(3):
        b.spend()
    assert b.remaining == 0
    with pytest.raises(BudgetExceeded):
        b.spend(label="fourth")


def test_token_budget_counts_api_usage_fields_for_each_api_style():
    assert tokens_from_usage({"prompt_token_count": 100, "candidates_token_count": 40}) == (100, 40)
    assert tokens_from_usage({"input_tokens": 7, "output_tokens": 3}) == (7, 3)
    assert tokens_from_usage({"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}) == (5, 2)
    # thinking tokens appear only in the total; they are billed, so they count
    assert sum(tokens_from_usage({"prompt_token_count": 10, "candidates_token_count": 5, "total_token_count": 30})) == 30

    class Usage:
        prompt_token_count = 11
        candidates_token_count = 4

    assert tokens_from_usage(Usage()) == (11, 4)


def test_usage_without_token_fields_is_an_error_not_zero():
    with pytest.raises(ValueError):
        tokens_from_usage({"model": "x"})


def test_token_budget_raises_when_passed_and_before_the_next_call():
    b = TokenBudget(100)
    b.record_usage({"prompt_token_count": 60, "candidates_token_count": 30})
    b.check(planned_tokens=10)
    with pytest.raises(BudgetExceeded):
        b.check(planned_tokens=11)
    with pytest.raises(BudgetExceeded):
        b.record_usage({"input_tokens": 5, "output_tokens": 6})
    with pytest.raises(BudgetExceeded):
        b.check()


def test_loop_budget_stops_an_agent_loop_on_steps_or_tokens():
    loop = LoopBudget(max_steps=2, max_tokens=1000)
    ran = 0
    with pytest.raises(BudgetExceeded):
        while True:
            loop.begin_step()
            ran += 1
            loop.record_usage({"input_tokens": 10, "output_tokens": 10})
    assert ran == 2
    loop = LoopBudget(max_steps=50, max_tokens=100)
    ran = 0
    with pytest.raises(BudgetExceeded):
        while True:
            loop.begin_step()
            ran += 1
            loop.record_usage({"input_tokens": 30, "output_tokens": 10})
    assert ran == 3


# ---------- approval record and gate ----------
def test_approval_record_loads_and_derives_the_cap_in_hours(tmp_path):
    rec = ApprovalRecord.load(write_approval(tmp_path))
    assert rec.approver == "owner" and rec.approved_cap_usd == 1.25
    assert rec.effective_cap_hours() == pytest.approx(5.0)               # 1.25 / 0.24 = 5.2 h, limited by 5 h
    rec = ApprovalRecord.load(write_approval(tmp_path, approved_cap_usd=1.0))
    assert rec.effective_cap_hours() == pytest.approx(1.0 / 0.24)        # the US$ cap binds first
    assert rec.effective_cap_hours(hard_cap_hours=4.0) == 4.0


@pytest.mark.parametrize("field", ["approver", "approved_on", "approved_cap_usd", "approved_hours", "estimate_usd", "estimate_hours"])
def test_approval_record_missing_a_field_is_refused(tmp_path, field):
    with pytest.raises(PermissionDenied):
        ApprovalRecord.load(write_approval(tmp_path, **{field: ""}))


def test_gate_refuses_missing_stale_future_and_over_cap(tmp_path):
    gate = PermissionGate(hard_cap_hours=5.0)
    with pytest.raises(PermissionDenied):
        gate.require_spend(None)
    with pytest.raises(PermissionDenied):
        gate.require_spend(tmp_path / "nope.json")
    old = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    with pytest.raises(PermissionDenied):
        gate.require_spend(write_approval(tmp_path, approved_on=old))
    future = (dt.date.today() + dt.timedelta(days=2)).isoformat()
    with pytest.raises(PermissionDenied):
        gate.require_spend(write_approval(tmp_path, approved_on=future))
    with pytest.raises(PermissionDenied):
        gate.require_spend(write_approval(tmp_path, estimate_usd=1.30))
    with pytest.raises(PermissionDenied):
        gate.require_spend(write_approval(tmp_path, estimate_hours=5.5))
    with pytest.raises(PermissionDenied):
        gate.require_spend(write_approval(tmp_path, approved_hours=6.0, estimate_hours=5.0))
    assert gate.require_spend(write_approval(tmp_path)).approval_id == "t1"


# ---------- pod creation ----------
def test_create_pod_allowed_with_a_valid_approval_records_the_pod(tmp_path):
    rp, calls = client(tmp_path)
    status, data = rp.create_pod({"name": "atom-kronos-k1-pilot", "env": {"K1_MAX_HOURS": "4.5"}}, write_approval(tmp_path))
    assert status == 200 and data["id"] == "newpod1"
    assert mutating(calls) == [("POST", "https://api.runpod.io/v2/pods")]
    entry = rp.registry.get("newpod1")
    assert entry["name"] == "atom-kronos-k1-pilot" and entry["approval_id"] == "t1" and entry["cap_hours"] == pytest.approx(5.0)


def test_create_pod_refused_without_approval_and_sends_nothing(tmp_path):
    rp, calls = client(tmp_path)
    with pytest.raises(PermissionDenied):
        rp.create_pod({"name": "atom-kronos-k1-pilot"})
    with pytest.raises(PermissionDenied):
        rp.create_pod({"name": "atom-kronos-k1-pilot"}, tmp_path / "missing.json")
    assert calls == []


def test_create_pod_refused_when_estimate_is_above_the_cap(tmp_path):
    rp, calls = client(tmp_path)
    with pytest.raises(PermissionDenied):
        rp.create_pod({"name": "atom-kronos-k1-pilot"}, write_approval(tmp_path, estimate_usd=2.0))
    assert calls == []


@pytest.mark.parametrize("name", ["other", "atom-k1-run", "atom-kronos", "vedas-fase1"])
def test_create_pod_refused_outside_the_prefix(tmp_path, name):
    rp, calls = client(tmp_path)
    with pytest.raises(PermissionError):
        rp.create_pod({"name": name}, write_approval(tmp_path))
    assert calls == []


def test_create_pod_refused_when_the_pod_runs_longer_than_the_approved_hours(tmp_path):
    rp, calls = client(tmp_path)
    with pytest.raises(PermissionDenied):
        rp.create_pod({"name": "atom-kronos-k1-pilot", "env": {"K1_MAX_HOURS": "5.5"}}, write_approval(tmp_path))
    with pytest.raises(PermissionDenied):  # the US$ cap shortens the allowed hours to 2.08 h
        rp.create_pod({"name": "atom-kronos-k1-pilot", "env": {"K1_MAX_HOURS": "4.5"}},
                      write_approval(tmp_path, approved_cap_usd=0.5, estimate_usd=0.4, estimate_hours=1.5))
    assert calls == []


def test_one_approval_covers_one_pod_and_a_named_approval_covers_only_that_name(tmp_path):
    rp, calls = client(tmp_path)
    ap = write_approval(tmp_path)
    rp.create_pod({"name": "atom-kronos-k1-pilot"}, ap)
    with pytest.raises(PermissionDenied):
        rp.create_pod({"name": "atom-kronos-k1-pilot"}, ap)
    assert len(mutating(calls)) == 1
    rp2, calls2 = client(tmp_path / "x") if (tmp_path / "x").mkdir() is None else (None, None)
    with pytest.raises(PermissionDenied):
        rp2.create_pod({"name": "atom-kronos-k1-other"}, write_approval(tmp_path / "x", pod_name="atom-kronos-k1-pilot"))
    assert calls2 == []


# ---------- touching pods ----------
def test_terminate_and_stop_refuse_pods_this_tool_did_not_create(tmp_path):
    rp, calls = client(tmp_path, pods=[{"id": "foreign1", "name": "atom-kronos-k1-pilot"}, {"id": "v1", "name": "vedas-fase1"}])
    for pod in ("foreign1", "v1", "unknown"):
        with pytest.raises(PermissionDenied):
            rp.terminate(pod)
        with pytest.raises(PermissionDenied):
            rp.stop(pod)
    assert mutating(calls) == []


def test_terminate_allowed_for_a_pod_it_created(tmp_path):
    rp, calls = client(tmp_path, pods=[{"id": "newpod1", "name": "atom-kronos-k1-pilot"}])
    rp.create_pod({"name": "atom-kronos-k1-pilot"}, write_approval(tmp_path))
    assert rp.terminate("newpod1")[0] == 200
    assert ("DELETE", "https://api.runpod.io/v2/pods/newpod1") in calls


def test_protected_pods_stay_protected_even_if_registered(tmp_path):
    rp, calls = client(tmp_path, pods=[{"id": "p1", "name": "ql-b2"}])
    rp.registry.add("p1", "ql-b2", ApprovalRecord.load(write_approval(tmp_path)))
    with pytest.raises(R.ProtectedPodError):
        rp.terminate("p1")
    assert mutating(calls) == []


# ---------- watchdog uses the same cap ----------
def test_watchdog_cap_is_the_approved_cap_and_may_only_be_lowered(tmp_path):
    reg = R.PodRegistry(tmp_path / "pods.jsonl")
    ap = write_approval(tmp_path, approved_cap_usd=1.0)
    reg.add("podA", "atom-kronos-k1-pilot", ApprovalRecord.load(ap), created_epoch=1000.0)
    cap, created = W.resolve_cap(str(ap), "podA", reg)
    assert cap == pytest.approx(1.0 / 0.24) and created == 1000.0
    assert W.resolve_cap(str(ap), "podA", reg, cap_hours_arg=2.0)[0] == 2.0
    with pytest.raises(PermissionDenied):
        W.resolve_cap(str(ap), "podA", reg, cap_hours_arg=4.9)
    with pytest.raises(PermissionDenied):
        W.resolve_cap(str(ap), "not-ours", reg)
    other = write_approval(tmp_path, "other.json", approval_id="t2")
    with pytest.raises(PermissionDenied):
        W.resolve_cap(str(other), "podA", reg)
    # and the pure decision applies that cap
    assert W.decide(1000.0 + cap * 3600, 1000.0, cap, "running", None, 900) == "terminate_cap"
    assert W.decide(1000.0 + cap * 3600 - 60, 1000.0, cap, "running", None, 900) == "wait"
