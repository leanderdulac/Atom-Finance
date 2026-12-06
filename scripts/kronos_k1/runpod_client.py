"""Minimal Runpod REST v2 client for the K1 pod, with a protected-name guard and a spend gate.

Research and paper only. Nothing in this module runs on import or on its own. The key is read
from a file path, never printed, and stripped from every error text.

Creating a pod spends money, so ``create_pod`` goes through ``scripts.guard.budget.PermissionGate``:

* it needs an approval record (a JSON file: approver, date, approved cap in US$ and hours, estimate);
* it refuses when the estimate is above the cap, when the approval is missing, malformed or older than
  seven days, when the name is not prefixed ``atom-kronos-k1-``, or when the approval's pod count is used;
* it refuses a pod whose ``K1_MAX_HOURS`` is above the approved hours.

Every pod it creates is written to a local registry (``PodRegistry``). ``terminate`` and ``stop`` refuse any
pod that is not in that registry, so the client can only end pods it created itself. It also refuses to
create, stop or delete a pod named ``ql-b1``, ``ql-b2`` or ``ql-b3``.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from scripts.guard.budget import ApprovalRecord, PermissionDenied, PermissionGate

BASE = "https://api.runpod.io/v2"
PROTECTED_NAMES = frozenset({"ql-b1", "ql-b2", "ql-b3"})
POD_PREFIXES = ("atom-kronos-k1-",)
HARD_CAP_HOURS = 5.0
PRICE_PER_HOUR_USD = 0.25


class ProtectedPodError(RuntimeError):
    pass


def assert_not_protected(name: str) -> None:
    if (name or "").strip().lower() in PROTECTED_NAMES:
        raise ProtectedPodError(f"refusing to touch protected pod {name!r}")


class PodRegistry:
    """JSONL file of the pods this tool created: id, name, created epoch, approval id and cap hours."""

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        self.path = Path(path or os.environ.get("ATOM_K1_POD_REGISTRY") or Path.home() / ".atom_k1" / "created_pods.jsonl")

    def records(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(ln) for ln in self.path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def get(self, pod_id: str) -> dict | None:
        return next((r for r in self.records() if r.get("id") == pod_id), None)

    def count_for(self, approval_id: str) -> int:
        return sum(1 for r in self.records() if r.get("approval_id") == approval_id)

    def add(self, pod_id: str, name: str, approval: ApprovalRecord, created_epoch: float | None = None) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"id": pod_id, "name": name, "created_epoch": created_epoch or time.time(), "approval_id": approval.approval_id,
               "cap_hours": approval.effective_cap_hours(HARD_CAP_HOURS), "cap_usd": approval.approved_cap_usd}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")


class Runpod:
    def __init__(self, key_path: str = "~/.secrets/runpod_api_key", opener=None, registry: PodRegistry | None = None,
                 gate: PermissionGate | None = None):
        self._key = Path(key_path).expanduser().read_text(encoding="utf-8").strip()
        self._open = opener or urllib.request.urlopen
        self.registry = registry or PodRegistry()
        self.gate = gate or PermissionGate(hard_cap_hours=HARD_CAP_HOURS)

    def _call(self, method: str, path: str, body: dict | None = None, timeout: int = 60):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data, method=method, headers={
            "Authorization": "Bearer " + self._key, "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with self._open(req, timeout=timeout) as r:
                txt = r.read().decode()
                return r.status, (json.loads(txt) if txt else None)
        except urllib.error.HTTPError as e:
            txt = e.read().decode().replace(self._key, "***")
            try:
                return e.code, json.loads(txt)
            except ValueError:
                return e.code, txt

    def pods(self) -> list[dict]:
        s, d = self._call("GET", "/pods")
        if s != 200:
            raise RuntimeError(f"list pods failed: {s}")
        return d if isinstance(d, list) else (d.get("pods") or d.get("data") or [])

    def _name_of(self, pod_id: str) -> str:
        for p in self.pods():
            if p.get("id") == pod_id:
                return str(p.get("name", ""))
        return ""

    def _assert_ours(self, pod_id: str) -> None:
        assert_not_protected(self._name_of(pod_id))
        if self.registry.get(pod_id) is None:
            raise PermissionDenied(f"pod {pod_id} was not created by this tool; refusing to touch it")

    def terminate(self, pod_id: str):
        self._assert_ours(pod_id)
        return self._call("DELETE", f"/pods/{pod_id}")

    def stop(self, pod_id: str):
        self._assert_ours(pod_id)
        return self._call("POST", f"/pods/{pod_id}/action", {"action": "STOP"})

    def create_pod(self, body: dict, approval: "ApprovalRecord | str | os.PathLike | None" = None):
        """Create a pod only under a valid approval record. Sends nothing when any check fails."""
        name = str(body.get("name", ""))
        assert_not_protected(name)
        if not name.startswith(POD_PREFIXES):
            raise PermissionDenied(f"pods must be named {POD_PREFIXES[0]}*; got {name!r}")
        rec = self.gate.require_spend(approval, name)
        if self.registry.count_for(rec.approval_id) >= rec.max_pods:
            raise PermissionDenied(f"approval {rec.approval_id} already covers {rec.max_pods} pod(s)")
        cap_h = rec.effective_cap_hours(HARD_CAP_HOURS)
        max_h = (body.get("env") or {}).get("K1_MAX_HOURS")
        if max_h is not None and float(max_h) > cap_h:
            raise PermissionDenied(f"K1_MAX_HOURS {max_h} is above the approved cap of {cap_h:.2f} h")
        status, data = self._call("POST", "/pods", body)
        pod_id = data.get("id") if isinstance(data, dict) else None
        if status in (200, 201) and pod_id:
            self.registry.add(str(pod_id), name, rec)
        return status, data


def k1_pod_body(name: str, gpu_id: str, token: str, repo_ref: str, snapshot_url: str, snapshot_sha256: str,
                image: str = "runpod/pytorch:2.8.0-py3.11-cuda12.8.1-cudnn-devel-ubuntu22.04", disk_gb: int = 50,
                extra_env: dict | None = None, cloud: str = "SECURE") -> dict:
    """The create-pod request the owner would approve. Builds a dict; sends nothing."""
    assert_not_protected(name)
    script = (
        "set -e; cd /workspace; "
        f"git clone --depth 1 -b {repo_ref} https://github.com/leanderdulac/Atom-Finance atom-kronos-k1; "
        "cd atom-kronos-k1; pip install -q -r scripts/kronos_k1/requirements-pod.txt; "
        "python -m scripts.kronos_k1.pod_entrypoint"
    )
    env = {"K1_TOKEN": token, "K1_SNAPSHOT_URL": snapshot_url, "K1_SNAPSHOT_SHA256": snapshot_sha256,
           "K1_MAX_HOURS": "4.5", "HF_HUB_DISABLE_TELEMETRY": "1", **(extra_env or {})}
    return {"name": name, "image": image, "cloud": cloud, "gpu": {"id": gpu_id, "count": 1}, "disk": disk_gb,
            "ports": ["8000/http"], "cmd": ["bash", "-lc", script], "env": env}
