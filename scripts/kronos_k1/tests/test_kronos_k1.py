"""Kronos K1 evaluation harness. Research and paper only; no network, no GPU, no weights download.

Uses a tiny randomly initialised Kronos so the sampling path, resumability and analysis run in seconds.
"""

from __future__ import annotations

import json
import math
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[3]
BACKEND = REPO / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

torch = pytest.importorskip("torch")
pytest.importorskip("pyarrow")

from scripts.kronos_k1 import analyze as A  # noqa: E402
from scripts.kronos_k1 import data as D  # noqa: E402
from scripts.kronos_k1 import metrics as X  # noqa: E402
from scripts.kronos_k1 import models as M  # noqa: E402
from scripts.kronos_k1 import run_forecasts as F  # noqa: E402
from scripts.kronos_k1 import runpod_client as R  # noqa: E402
from scripts.kronos_k1 import server as S  # noqa: E402
from scripts.kronos_k1 import watchdog as W  # noqa: E402


# ---------- synthetic market ----------
def make_market_files(tmp_path: Path, n_names: int = 24, n_days: int = 1000, seed: int = 3) -> Path:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2013-01-02", periods=n_days)
    rows = []
    for i in range(n_names):
        r = rng.normal(0.0004, 0.02, n_days)
        close = 20 * np.exp(np.cumsum(r))
        op = close * (1 + rng.normal(0, 0.003, n_days))
        hi = np.maximum(op, close) * (1 + np.abs(rng.normal(0, 0.004, n_days)))
        lo = np.minimum(op, close) * (1 - np.abs(rng.normal(0, 0.004, n_days)))
        vol = rng.integers(2_000_00, 9_000_00, n_days).astype(float)
        rows.append(pd.DataFrame({"ticker": f"TST{i:02d}3", "date": dates, "open": op, "high": hi, "low": lo, "close": close,
                                  "volume": vol, "amount": vol * close, "trades": 100, "adj_source": "unadjusted"}))
    df = pd.concat(rows, ignore_index=True)
    path = tmp_path / "b3_daily_ohlcv.parquet"
    df.to_parquet(path, index=False)
    import hashlib
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    (tmp_path / "manifest.json").write_text(json.dumps({"artifact": {"sha256": sha}}))
    return path


@pytest.fixture()
def market_path(tmp_path):
    return make_market_files(tmp_path)


@pytest.fixture()
def market(market_path):
    return D.load_market(market_path)


# ---------- metrics ----------
def test_crps_ensemble_matches_bruteforce():
    rng = np.random.default_rng(0)
    s = rng.normal(0, 1, (7, 20))
    y = rng.normal(0, 1, 7)
    got = X.crps_ensemble(s, y)
    for i in range(7):
        t1 = np.mean(np.abs(s[i] - y[i]))
        t2 = sum(abs(a - b) for a in s[i] for b in s[i]) / (2 * 20 * 19)
        assert got[i] == pytest.approx(t1 - t2, abs=1e-12)


def test_crps_gaussian_matches_ensemble_limit():
    rng = np.random.default_rng(1)
    big = rng.normal(0.01, 0.05, (3, 200_000))
    y = np.array([0.0, 0.05, -0.1])
    g = X.crps_gaussian(np.full(3, 0.01), np.full(3, 0.05), y)
    e = X.crps_ensemble(big[:, :4000], y)
    assert np.allclose(g, e, atol=2e-3)


def test_calibration_of_calibrated_gaussian():
    rng = np.random.default_rng(2)
    y = rng.normal(0, 0.03, 20000)
    lo, hi = X.gaussian_interval(np.zeros_like(y), np.full_like(y, 0.03), 0.8)
    assert X.interval_coverage(lo, hi, y) == pytest.approx(0.8, abs=0.01)
    s = rng.normal(0, 0.03, (20000, 20))
    lo, hi = X.sample_interval(s, 0.8)
    assert 0.7 < X.interval_coverage(lo, hi, y) < 0.85  # 20 samples: noisy edges, slightly narrow


def test_ic_and_decile_on_perfect_signal():
    rng = np.random.default_rng(3)
    real = rng.normal(0, 0.05, 100)
    assert X.spearman_ic(real, real) == pytest.approx(1.0)
    d = X.decile_long_short(real, real)
    assert d["ls"] > 0 and d["k"] == 10
    assert X.decile_long_short(-real, real)["ls"] < 0
    assert math.isnan(X.spearman_ic(np.zeros(20), real[:20]))


def test_ic_summary_tstat():
    s = X.ic_summary([0.05, 0.02, 0.08, 0.01, 0.06, 0.04])
    assert s["mean_ic"] == pytest.approx(0.04333, abs=1e-4)
    assert s["t_stat"] > 3


def test_hit_rate_ignores_zero_scores():
    h = X.hit_rate(np.array([1.0, -1.0, 0.0, 2.0]), np.array([0.5, 0.2, 0.3, 0.1]))
    assert h["n"] == 3 and h["hit"] == pytest.approx(2 / 3)


def test_dsr_deflates_with_more_trials():
    rng = np.random.default_rng(4)
    r = rng.normal(0.01, 0.03, 108)
    a = X.sharpe_block(r, 2)
    b = X.sharpe_block(r, 6)
    c = X.sharpe_block(r, 60)
    assert a["dsr"] > b["dsr"] > c["dsr"]
    assert b["n_trials"] == 6


def test_net_of_cost_charges_four_one_way_trades():
    assert X.net_of_cost(np.array([0.01]), 25.0)[0] == pytest.approx(0.01 - 0.01)


# ---------- data and no lookahead ----------
def test_origins_are_month_ends_with_room_for_horizon(market):
    origins = D.month_end_origins(market)
    assert origins and all(o >= pd.Timestamp("2015-01-01") for o in origins)
    s = pd.Series(pd.to_datetime(market.sessions))
    for o in origins:
        nxt = s[s > o]
        assert len(nxt) >= 20
        assert o.month != nxt.iloc[0].month


def test_context_and_baselines_ignore_future_rows(market_path, market):
    origin = D.month_end_origins(market)[3]
    base = D.eligible_contexts(market, origin, top_n=50)
    stats = {c.ticker: D.past_stats(c.frame, market, origin) for c in base}
    # Corrupt every row after the origin and reload the same logic
    df = pd.read_parquet(market_path)
    df.loc[df["date"] > origin, ["open", "high", "low", "close"]] *= 7.0
    df.loc[df["date"] > origin, "amount"] *= 1000.0
    p2 = market_path.with_name("perturbed.parquet")
    df.to_parquet(p2, index=False)
    m2 = D.load_market(p2, verify=False)
    again = D.eligible_contexts(m2, origin, top_n=50)
    assert [c.ticker for c in again] == [c.ticker for c in base]
    for a, b in zip(base, again, strict=True):
        pd.testing.assert_frame_equal(a.frame, b.frame)
        assert D.past_stats(b.frame, m2, origin) == stats[b.ticker]
        assert b.frame["date"].max() == origin
    # ...while the realised return does see the future (it is the label)
    t = base[0].ticker
    assert D.realized_log_returns(m2, t, origin)[20] != pytest.approx(D.realized_log_returns(market, t, origin)[20])


def test_realized_return_uses_sessions_after_origin(market):
    origin = D.month_end_origins(market)[0]
    t = "TST003"
    g = market.frames[t]
    oi = D.session_index(market, origin)
    want = math.log(g["close"].iloc[oi + 5] / g["close"].iloc[oi])
    assert D.realized_log_returns(market, t, origin)[5] == pytest.approx(want)


def test_purge_removes_overlap(market):
    origins = D.month_end_origins(market)
    for h in (5, 20):
        kept = D.purged_origins(market, origins, h)
        idx = [D.session_index(market, o) for o in kept]
        assert all(b - a >= h for a, b in zip(idx, idx[1:], strict=False))
    assert len(D.purged_origins(market, origins, 5)) == len(origins)
    assert len(D.purged_origins(market, origins, 20, embargo=3)) <= len(D.purged_origins(market, origins, 20))


def test_universe_guards_drop_jumps_and_illiquid(market_path):
    df = pd.read_parquet(market_path)
    origin = pd.Timestamp("2015-06-30")
    jump = df["ticker"].eq("TST013") & (df["date"] == df.loc[df["date"] <= origin, "date"].iloc[-100:].iloc[0])
    df.loc[df["ticker"].eq("TST013") & (df["date"] >= df.loc[jump, "date"].iloc[0]), ["open", "high", "low", "close"]] *= 3.0
    df.loc[df["ticker"].eq("TST023"), "amount"] = 1000.0
    p = market_path.with_name("g.parquet")
    df.to_parquet(p, index=False)
    m = D.load_market(p, verify=False)
    o = D.session_index(m, origin)
    o = pd.Timestamp(m.sessions[o])
    names = {c.ticker for c in D.eligible_contexts(m, o, top_n=100)}
    assert "TST013" not in names and "TST023" not in names and "TST033" in names


def test_snapshot_hash_mismatch_is_refused(market_path):
    (market_path.parent / "manifest.json").write_text(json.dumps({"artifact": {"sha256": "0" * 64}}))
    with pytest.raises(ValueError, match="sha256 mismatch"):
        D.load_market(market_path)


# ---------- tiny Kronos ----------
@pytest.fixture(scope="module")
def tiny_predictor():
    from app.models.kronos import Kronos, KronosPredictor, KronosTokenizer

    torch.manual_seed(0)
    tok = KronosTokenizer(d_in=6, d_model=32, n_heads=2, ff_dim=64, n_enc_layers=1, n_dec_layers=1, ffn_dropout_p=0.0,
                          attn_dropout_p=0.0, resid_dropout_p=0.0, s1_bits=4, s2_bits=4, beta=0.05, gamma0=1.0,
                          gamma=1.1, zeta=0.05, group_size=4)
    mdl = Kronos(s1_bits=4, s2_bits=4, n_layers=2, d_model=32, n_heads=2, ff_dim=64, ffn_dropout_p=0.0,
                 attn_dropout_p=0.0, resid_dropout_p=0.0, token_dropout_p=0.0, learn_te=True)
    tok.eval()
    mdl.eval()
    return KronosPredictor(mdl, tok, device="cpu", max_context=64)


def _frames(market, n=3, ctx=64):
    origin = D.month_end_origins(market)[2]
    ctxs = D.eligible_contexts(market, origin, top_n=n, max_context=ctx)
    return origin, ctxs


def test_sample_paths_shape_and_seed(tiny_predictor, market):
    _, ctxs = _frames(market)
    fr = [c.frame for c in ctxs]
    a = M.sample_paths(tiny_predictor, fr, [f["date"] for f in fr], 6, 4, seed=11, top_p=0.9)
    b = M.sample_paths(tiny_predictor, fr, [f["date"] for f in fr], 6, 4, seed=11, top_p=0.9)
    c = M.sample_paths(tiny_predictor, fr, [f["date"] for f in fr], 6, 4, seed=12, top_p=0.9)
    assert a.shape == (3, 4, 6, 6)
    assert np.array_equal(a, b) and not np.array_equal(a, c)
    assert np.isfinite(a).all()


def test_sample_paths_equals_vendored_predict_batch_with_one_sample(tiny_predictor, market):
    _, ctxs = _frames(market)
    fr = [c.frame for c in ctxs]
    ts = [f["date"] for f in fr]
    mine = M.sample_paths(tiny_predictor, fr, ts, 5, 1, seed=5, top_p=0.9)[:, 0]
    ys = [pd.Series(M.future_sessions(t.iloc[-1], 5)) for t in ts]
    torch.manual_seed(5)
    ref = tiny_predictor.predict_batch([f[["open", "high", "low", "close", "volume"]].assign(amount=f["amount"]) for f in fr],
                                       ts, ys, pred_len=5, T=1.0, top_k=0, top_p=0.9, sample_count=1, verbose=False)
    for k in range(3):
        assert np.allclose(mine[k], ref[k][M.FEATURES].to_numpy(), rtol=1e-4, atol=1e-4)


def test_mixed_context_length_is_rejected(tiny_predictor, market):
    _, ctxs = _frames(market)
    fr = [ctxs[0].frame, ctxs[1].frame.iloc[5:]]
    with pytest.raises(ValueError, match="one context length"):
        M.sample_paths(tiny_predictor, fr, [f["date"] for f in fr], 3, 2)


def test_pins_are_full_shas_and_cover_every_repo():
    for rev in M.revisions_table().values():
        assert len(rev) == 40 and set(rev) <= set("0123456789abcdef")
    assert M.MODEL_SPECS["mini"].tokenizer_repo.endswith("Tokenizer-2k")
    assert M.MODEL_SPECS["small"].tokenizer_repo.endswith("Tokenizer-base")
    assert M.MODEL_SPECS["base"].tokenizer_repo.endswith("Tokenizer-base")
    assert M.SAMPLING["T"] == 1.0 and M.SAMPLING["top_p"] == 0.9


# ---------- resumable run ----------
@pytest.fixture()
def patched_models(monkeypatch, tiny_predictor):
    monkeypatch.setattr(M, "load_predictor", lambda name, device="cpu", max_context=512: tiny_predictor)
    monkeypatch.setattr(D, "MAX_CONTEXT", 64)
    monkeypatch.setattr(D, "MIN_CONTEXT", 64)
    real = D.eligible_contexts
    monkeypatch.setattr(F.D, "eligible_contexts", lambda m, o, top_n=100, **kw: real(m, o, top_n=top_n, max_context=64, min_context=64))
    monkeypatch.setattr(F, "PRED_LEN", 20)


def run_args(tmp_path, market_path, **over):
    argv = ["--snapshot", str(market_path), "--out", str(tmp_path / "out"), "--models", "mini,small", "--samples", "3",
            "--top-n", "4", "--max-origins", "3", "--device", "cpu", "--max-seqs", "6"]
    for k, v in over.items():
        argv += [f"--{k.replace('_', '-')}", str(v)]
    return F.build_parser().parse_args(argv)


def test_run_is_resumable_and_skips_finished_shards(tmp_path, market_path, patched_models):
    st = F.run(run_args(tmp_path, market_path))
    out = tmp_path / "out"
    shards = sorted((out / "forecasts").glob("*/*.npz"))
    assert len(shards) == 6 and st["state"] == "forecasts_complete"
    lines = (out / "timings.jsonl").read_text().splitlines()
    assert len(lines) == 6
    z = np.load(shards[0])
    assert z["log_paths"].shape == (4, 3, 20) and np.isfinite(z["log_paths"]).all()
    # a second run does no work
    F.run(run_args(tmp_path, market_path))
    assert len((out / "timings.jsonl").read_text().splitlines()) == 6
    # remove one shard: only that one is recomputed, and bit-identically (seeded)
    victim = shards[2]
    before = np.load(victim)["log_paths"].copy()
    victim.unlink()
    F.run(run_args(tmp_path, market_path))
    assert len((out / "timings.jsonl").read_text().splitlines()) == 7
    assert np.array_equal(np.load(victim)["log_paths"], before)
    assert not list(out.rglob("*.tmp*"))


def test_deadline_stops_cleanly_and_keeps_shards(tmp_path, market_path, patched_models):
    st = F.run(run_args(tmp_path, market_path, max_seconds=0.001))
    assert st["state"] == "stopped_deadline"
    st2 = F.run(run_args(tmp_path, market_path))
    assert st2["state"] == "forecasts_complete"


def test_cuda_oom_halves_the_batch(tiny_predictor, market, monkeypatch):
    origin, ctxs = _frames(market, n=4)
    calls = []
    real = M.sample_paths

    def flaky(pred, frames, ts, pred_len, n, **kw):
        calls.append(len(frames))
        if len(frames) > 2:
            raise RuntimeError("CUDA out of memory. Tried to allocate")
        return real(pred, frames, ts, pred_len, n, **kw)

    monkeypatch.setattr(M, "sample_paths", flaky)
    monkeypatch.setitem(sys.modules, "torch", type("T", (), {"cuda": type("C", (), {"empty_cache": staticmethod(lambda: None)})})
                        if False else torch)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: None)
    tick, arr, _ = F.forecast_shard(tiny_predictor, M.MODEL_SPECS["mini"], ctxs, origin, 2, 8, "cpu")
    assert calls[:2] == [4, 2] and len(tick) == 4 and arr.shape == (4, 2, 20)


# ---------- analysis ----------
def test_analysis_pipeline_rewards_a_real_signal(tmp_path, market_path, market):
    """Fake shards whose samples centre on the realised return must score high; pure noise must not."""
    out = tmp_path / "out"
    rng = np.random.default_rng(7)
    origins = D.month_end_origins(market)[:12]
    for model, informed in (("mini", True), ("small", False)):
        for o in origins:
            ctxs = D.eligible_contexts(market, o, top_n=20, max_context=256, min_context=256)
            tickers = [c.ticker for c in ctxs]
            arr = np.zeros((len(tickers), 8, 20), np.float32)
            for i, t in enumerate(tickers):
                r = D.realized_log_returns(market, t, o)
                for h in (5, 20):
                    centre = 0.7 * r[h] if informed else 0.0
                    arr[i, :, h - 1] = centre + rng.normal(0, 0.05 * math.sqrt(h / 5), 8)
            F.atomic_savez(F.shard_path(out, model, o), tickers=np.array(tickers), log_paths=arr, origin=np.array(o.date().isoformat()))
    args = A.build_parser().parse_args(["--snapshot", str(market_path), "--out", str(out), "--models", "mini,small",
                                        "--cutoff", "2015-06-30"])
    monkey_min = D.MIN_CONTEXT
    D.MIN_CONTEXT = 256
    try:
        res = A.analyze(args)
    finally:
        D.MIN_CONTEXT = monkey_min
    t = res["table"]["all"]["h20"]
    assert t["mini"]["ic"]["mean_ic"] > 0.5 and t["mini"]["ic"]["t_stat"] > 5
    assert abs(t["small"]["ic"]["mean_ic"]) < 0.3
    assert t["mini"]["crps_skill_vs_rw"] > t["small"]["crps_skill_vs_rw"]
    assert t["mini"]["portfolio_gross"]["n_trials"] == 4
    assert res["n_trials_dsr"] == 4 and res["n_trials_dsr_incl_baselines"] == 8
    assert (out / "RESULTS.md").exists() and res["eligible_for_live_trading"] is False
    # every number RESULTS.md printed is in the ledger, and an altered number is not
    from scripts.report_guard import check_report as CR

    status, findings = CR.check_file(out / "RESULTS.md", out)
    assert status == "ok" and len(findings) > 10
    assert (out / "evidence.jsonl").exists()
    md = (out / "RESULTS.md").read_text()
    led = CR.load_ledger(out / "RESULTS.md", CR.declared_sources(md))
    assert any(f.status == "missing" for f in CR.check_text(md.replace("| 0.", "| 7.", 1), led))
    assert res["table"]["post_cutoff"]["h20"]["mini"]["n_origins_used"] <= res["table"]["all"]["h20"]["mini"]["n_origins_used"]


# ---------- server ----------
def _get(url, token=None, method="GET"):
    req = urllib.request.Request(url, method=method, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_server_is_token_gated_read_only_and_jailed(tmp_path):
    (tmp_path / "status.json").write_text('{"state":"running"}')
    (tmp_path / "forecasts" / "mini").mkdir(parents=True)
    (tmp_path / "forecasts" / "mini" / "2020-01-31.npz").write_bytes(b"x")
    (tmp_path / "secret.txt").write_text("nope")
    token = "t" * 32
    httpd = S.serve(tmp_path, 0, token, host="127.0.0.1")
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        assert _get(base + "/health")[0] == 200
        assert _get(base + "/status")[0] == 401
        assert _get(base + "/status", "wrong")[0] == 401
        assert _get(base + f"/status?token={token}")[0] == 401  # token in the URL is never accepted
        code, body = _get(base + "/status", token)
        assert code == 200 and json.loads(body)["state"] == "running"
        assert _get(base + "/files/forecasts/mini/2020-01-31.npz", token)[0] == 200
        assert _get(base + "/files/secret.txt", token)[0] == 404
        assert _get(base + "/files/../secret.txt", token)[0] == 404
        assert _get(base + "/files/forecasts/mini/../../secret.txt", token)[0] == 404
        for m in ("POST", "PUT", "DELETE", "PATCH"):
            assert _get(base + "/status", token, method=m)[0] == 405
        assert _get(base + "/results", token)[0] == 404
        assert _get(base + "/archive", token)[0] == 200
    finally:
        httpd.shutdown()


def test_server_refuses_short_or_missing_token(tmp_path):
    with pytest.raises(ValueError):
        S.serve(tmp_path, 0, "short", host="127.0.0.1")
    with pytest.raises(ValueError):
        S.serve(tmp_path, 0, "", host="127.0.0.1")


def test_server_symlink_cannot_escape(tmp_path):
    root = tmp_path / "run"
    (root / "forecasts" / "mini").mkdir(parents=True)
    outside = tmp_path / "outside.npz"
    outside.write_bytes(b"secret")
    (root / "forecasts" / "mini" / "2020-01-31.npz").symlink_to(outside)
    assert S.servable(root, "forecasts/mini/2020-01-31.npz") is None


# ---------- runpod guard and watchdog ----------
class FakeResp:
    def __init__(self, status, payload):
        self.status, self._p = status, payload

    def read(self):
        return json.dumps(self._p).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def make_client(tmp_path, pods):
    key = tmp_path / "key"
    key.write_text("SECRETKEY123")
    log = []

    def opener(req, timeout=0):
        log.append((req.get_method(), req.full_url))
        if req.get_method() == "GET":
            return FakeResp(200, pods)
        return FakeResp(200, {})

    return R.Runpod(str(key), opener=opener, registry=R.PodRegistry(tmp_path / "pods.jsonl")), log


def approval_file(tmp_path, **kw):
    import datetime as dt

    rec = {"approver": "owner", "approved_on": dt.date.today().isoformat(), "approved_cap_usd": 1.25, "approved_hours": 5.0,
           "estimate_usd": 1.1, "estimate_hours": 4.65, "price_per_hour_usd": 0.24, **kw}
    p = tmp_path / "approval.json"
    p.write_text(json.dumps(rec))
    return p


@pytest.mark.parametrize("name", ["ql-b1", "ql-b2", "ql-b3", "QL-B2"])
def test_client_refuses_protected_pods(tmp_path, name):
    rp, log = make_client(tmp_path, [{"id": "p1", "name": name}])
    with pytest.raises(R.ProtectedPodError):
        rp.terminate("p1")
    with pytest.raises(R.ProtectedPodError):
        rp.stop("p1")
    with pytest.raises(R.ProtectedPodError):
        rp.create_pod({"name": name}, approval_file(tmp_path))
    assert all(m == "GET" for m, _ in log)  # nothing mutating was sent


def test_client_create_needs_owner_approval_and_prefix(tmp_path):
    rp, log = make_client(tmp_path, [])
    with pytest.raises(PermissionError):
        rp.create_pod({"name": "atom-kronos-k1-run"})
    with pytest.raises(PermissionError):
        rp.create_pod({"name": "other"}, approval_file(tmp_path))
    assert log == []
    assert rp.create_pod({"name": "atom-kronos-k1-run"}, approval_file(tmp_path))[0] == 200


def test_client_terminates_its_own_pod(tmp_path):
    rp, log = make_client(tmp_path, [{"id": "p9", "name": "atom-kronos-k1-run"}])
    ap = R.ApprovalRecord.load(approval_file(tmp_path))
    rp.registry.add("p9", "atom-kronos-k1-run", ap)
    assert rp.terminate("p9")[0] == 200
    assert ("DELETE", "https://api.runpod.io/v2/pods/p9") in log


def test_pod_body_never_embeds_runpod_key_and_exposes_one_port():
    body = R.k1_pod_body("atom-kronos-k1-run", "NVIDIA RTX 2000 Ada Generation", "t" * 32, "cursor/kronos-b3-k1",
                         "https://example.invalid/s.parquet", "a" * 64)
    assert body["ports"] == ["8000/http"] and "RUNPOD" not in json.dumps(body["env"])
    assert float(body["env"]["K1_MAX_HOURS"]) <= 4.75
    with pytest.raises(R.ProtectedPodError):
        R.k1_pod_body("ql-b1", "x", "t" * 32, "r", "u", "s")


def test_watchdog_decisions():
    t0 = 1000.0
    cap = 5.0 * 3600
    assert W.decide(t0 + 60, t0, 5.0, "running", None, 900) == "wait"
    assert W.decide(t0 + cap, t0, 5.0, "running", None, 900) == "terminate_cap"
    assert W.decide(t0 + cap + 1, t0, 5.0, None, None, 900) == "terminate_cap"
    assert W.decide(t0 + 4000, t0, 5.0, "results_ready", t0 + 3000, 900) == "terminate_done"
    assert W.decide(t0 + 3500, t0, 5.0, "results_ready", t0 + 3000, 900) == "wait"
    assert R.HARD_CAP_HOURS == 5.0


def test_entrypoint_caps_budget_below_five_hours():
    from scripts.kronos_k1 import pod_entrypoint as E

    assert E.HARD_MAX_HOURS < R.HARD_CAP_HOURS
    assert threading.active_count() >= 1


def test_no_live_trading_and_no_secret_strings():
    root = REPO / "scripts" / "kronos_k1"
    text = "\n".join(p.read_text() for p in root.glob("*.py"))
    assert "eligible_for_live_trading" in text
    assert "eligible_for_live_trading = True" not in text and "eligible_for_live_trading=True" not in text
    assert "ibm_quantum_token" not in text


# ---------- snapshot builder ----------
def cotahist_line(date="20200102", ticker="TEST3", species="ON", o=1000, h=1100, lo=900, c=1050, qty=1000, amt=1_050_000,
                  bdi="02", tpmerc="010"):
    line = ["0"] * 245
    def put(a, b, text, right=True):
        s = str(text)
        s = s.rjust(b - a, "0") if right else s.ljust(b - a)
        line[a:b] = list(s)
    put(0, 2, "01"); put(2, 10, date); put(10, 12, bdi); put(12, 24, ticker, False); put(24, 27, tpmerc)
    put(39, 49, species, False); put(56, 69, o); put(69, 82, h); put(82, 95, lo); put(108, 121, c)
    put(147, 152, 55); put(152, 170, qty); put(170, 188, amt)
    return "".join(line)


def test_cotahist_line_parser_filters_and_scales():
    from scripts.kronos_k1 import build_b3_snapshot as B

    rec = B.parse_line(cotahist_line())
    assert rec[1] == "TEST3" and rec[2:6] == (10.0, 11.0, 9.0, 10.5) and rec[6] == 1000.0 and rec[7] == 10500.0 and rec[8] == 55.0
    assert B.parse_line(cotahist_line(bdi="12")) is None  # not the standard lot
    assert B.parse_line(cotahist_line(tpmerc="070")) is None  # not the cash market
    assert B.parse_line(cotahist_line(ticker="BOVA11", species="CI")) is None  # ETF
    assert B.parse_line(cotahist_line(ticker="TEST3F", species="ON")) is None  # fractional lot ticker


def _ca_module():
    import os

    from scripts.kronos_k1 import build_b3_snapshot as B

    for cand in (os.environ.get("K1_CORPORATE_ACTIONS", ""), str(REPO / "backend/app/models/corporate_actions.py")):
        if cand and Path(cand).exists():
            return B.load_corporate_actions(Path(cand))
    pytest.skip("PR #70 corporate_actions.py not available (set K1_CORPORATE_ACTIONS)")


def test_grupamento_is_back_adjusted_and_volume_scaled():
    from scripts.kronos_k1 import build_b3_snapshot as B

    ca = _ca_module()
    n = 40
    ordinals = np.arange(737000, 737000 + n)
    close = np.full(n, 1.0) * (1 + 0.001 * np.arange(n))
    qty = np.full(n, 100_000.0)
    split_at = 25
    close[split_at:] *= 10.0  # 1-for-10 grupamento on day 25: price x10, share count /10
    qty[split_at:] /= 10.0
    df = pd.DataFrame({"ordinal": ordinals, "open": close, "high": close, "low": close, "close": close, "qty": qty,
                       "amount": close * qty, "trades": 10.0})
    ev = ca.events_from_chart_splits("TEST3", [(int(ordinals[split_at]), 0.1)])
    out, _ = B.adjust_ticker(ca, "TEST3", df, ev)
    ret = out["close"].to_numpy()
    assert np.abs(ret[1:] / ret[:-1] - 1.0).max() < 0.01  # no jump left
    assert out["volume"].iloc[0] == pytest.approx(10_000.0)  # old volume restated in new shares
    assert out["close"].iloc[-1] == pytest.approx(close[-1])  # latest price is untouched
    assert set(out["adj_source"]) <= {"b3", "unadjusted"} and (out["adj_source"] == "b3").sum() == 1


def test_committed_manifest_matches_pins_and_is_paper_only():
    mf = REPO / "docs" / "reports" / "kronos-b3" / "snapshot-manifest.json"
    if not mf.exists():
        pytest.skip("manifest not generated")
    m = json.loads(mf.read_text())
    assert m["eligible_for_live_trading"] is False and len(m["artifact"]["sha256"]) == 64
    assert m["adjustment_module"]["sha256"].startswith("98ed156c")
