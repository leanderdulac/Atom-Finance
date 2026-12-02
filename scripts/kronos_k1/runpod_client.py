"""Minimal Runpod REST v2 client for the K1 pod, with a protected-name guard.

Research and paper only. Nothing in this module runs on import or on its own. The key is read
from a file path, never printed, and stripped from every error text. The client refuses to create,
stop or delete any pod named ``ql-b1``, ``ql-b2`` or ``ql-b3``, and refuses to create a pod whose
name is not prefixed ``atom-k1-`` or ``atom-kronos-k1-``. Creating a pod spends money: ``create_pod`` needs
``approved_by_owner=True``, which only the owner's written approval of a spend cap may set.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://api.runpod.io/v2"
PROTECTED_NAMES = frozenset({"ql-b1", "ql-b2", "ql-b3"})
POD_PREFIXES = ("atom-k1-", "atom-kronos-k1-")
HARD_CAP_HOURS = 5.0
PRICE_PER_HOUR_USD = 0.25


class ProtectedPodError(RuntimeError):
    pass


def assert_not_protected(name: str) -> None:
    if (name or "").strip().lower() in PROTECTED_NAMES:
        raise ProtectedPodError(f"refusing to touch protected pod {name!r}")


class Runpod:
    def __init__(self, key_path: str = "/home/box/.secrets/runpod_api_key", opener=None):
        self._key = Path(key_path).read_text(encoding="utf-8").strip()
        self._open = opener or urllib.request.urlopen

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

    def terminate(self, pod_id: str):
        assert_not_protected(self._name_of(pod_id))
        return self._call("DELETE", f"/pods/{pod_id}")

    def stop(self, pod_id: str):
        assert_not_protected(self._name_of(pod_id))
        return self._call("POST", f"/pods/{pod_id}/action", {"action": "STOP"})

    def create_pod(self, body: dict, approved_by_owner: bool = False):
        name = str(body.get("name", ""))
        assert_not_protected(name)
        if not name.startswith(POD_PREFIXES):
            raise ValueError(f"K1 pods must be named {POD_PREFIXES[0]}* or {POD_PREFIXES[1]}*")
        if not approved_by_owner:
            raise PermissionError("creating a pod spends money; needs the owner's approval")
        return self._call("POST", "/pods", body)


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
