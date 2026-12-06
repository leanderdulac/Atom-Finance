"""Box-side watchdog for the K1 pod. Terminates the pod at the hard cap or when the run is done.

Research and paper only. It is the authoritative stop; the in-pod entrypoint also stops itself.
Run it from the box before, or immediately after, the pod is created, and leave it running.

    python -m scripts.kronos_k1.watchdog --pod-id <id> --approval <approval.json> [--cap-hours 5]

Design:
  * every 30 s list pods; if the pod is gone, exit;
  * if ``now - created > cap`` terminate (retry up to 10 times) and exit non-zero;
  * if the pod served ``status.state`` in ``done_states`` for ``grace`` seconds, terminate;
  * the cap is the one in the approval record (hours, shortened so hours x price stays within the US$ cap);
    ``--cap-hours`` may only lower it;
  * never touches a pod named ql-b1, ql-b2 or ql-b3, or a pod the client did not create (the client raises);
  * it never prints the API key or the serve token.
"""

from __future__ import annotations

import argparse
import time
import urllib.request

from scripts.guard.budget import ApprovalRecord, PermissionDenied

from .runpod_client import HARD_CAP_HOURS, PodRegistry, ProtectedPodError, Runpod


def decide(now: float, created: float, cap_hours: float, state: str | None, done_since: float | None,
           grace_s: float, done_states=("results_ready", "failed")) -> str:
    """Pure decision: 'terminate_cap', 'terminate_done' or 'wait'."""
    if now - created >= cap_hours * 3600.0:
        return "terminate_cap"
    if state in done_states and done_since is not None and now - done_since >= grace_s:
        return "terminate_done"
    return "wait"


def resolve_cap(approval_path: str, pod_id: str, registry: PodRegistry, cap_hours_arg: float = 0.0,
                created_epoch_arg: float = 0.0) -> tuple[float, float]:
    """Cap hours and creation epoch for a pod, from its approval record and the registry. Raises PermissionDenied.

    The cap is the same one the client applied at creation: approved hours, shortened so that hours x
    price stays within the approved US$ cap. A ``--cap-hours`` argument may lower it, never raise it.
    """
    rec = ApprovalRecord.load(approval_path)
    entry = registry.get(pod_id)
    if entry is None:
        raise PermissionDenied(f"pod {pod_id} was not created by this tool")
    if entry.get("approval_id") != rec.approval_id:
        raise PermissionDenied(f"pod {pod_id} was created under approval {entry.get('approval_id')}, not {rec.approval_id}")
    cap = rec.effective_cap_hours(HARD_CAP_HOURS)
    if cap_hours_arg:
        if cap_hours_arg > cap:
            raise PermissionDenied(f"--cap-hours {cap_hours_arg} is above the approved cap of {cap:.3f} h")
        cap = cap_hours_arg
    created = created_epoch_arg or float(entry.get("created_epoch") or 0.0)
    if not created:
        raise PermissionDenied("creation time unknown; pass --created-epoch")
    return cap, created


def poll_state(url: str, token: str) -> str | None:
    try:
        req = urllib.request.Request(url.rstrip("/") + "/status", headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=15) as r:
            import json
            return json.loads(r.read().decode()).get("state")
    except Exception:
        return None


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pod-id", required=True)
    ap.add_argument("--approval", required=True, help="approval record JSON; its cap is the watchdog cap")
    ap.add_argument("--created-epoch", type=float, default=0.0, help="default: the registry's creation time")
    ap.add_argument("--cap-hours", type=float, default=0.0, help="may only lower the approved cap")
    ap.add_argument("--registry", default="")
    ap.add_argument("--grace-seconds", type=float, default=900.0, help="after results_ready, keep the pod this long for download")
    ap.add_argument("--status-url", default="")
    ap.add_argument("--token-file", default="")
    ap.add_argument("--key-path", default="~/.secrets/runpod_api_key")
    a = ap.parse_args()
    try:
        a.cap_hours, a.created_epoch = resolve_cap(a.approval, a.pod_id, PodRegistry(a.registry or None), a.cap_hours,
                                                   a.created_epoch)
    except PermissionDenied as exc:
        raise SystemExit(f"refused: {exc}") from None
    print(f"cap hours {a.cap_hours:.3f}", flush=True)
    rp = Runpod(a.key_path, registry=PodRegistry(a.registry or None))
    token = open(a.token_file, encoding="utf-8").read().strip() if a.token_file else ""
    done_since = None
    while True:
        time.sleep(30)
        try:
            if a.pod_id not in [p.get("id") for p in rp.pods()]:
                print("pod gone", flush=True)
                return
            state = poll_state(a.status_url, token) if a.status_url and token else None
            if state in ("results_ready", "failed") and done_since is None:
                done_since = time.time()
            action = decide(time.time(), a.created_epoch, a.cap_hours, state, done_since, a.grace_seconds)
        except ProtectedPodError:
            raise SystemExit("protected pod") from None
        except Exception as exc:
            print("poll error", type(exc).__name__, flush=True)
            continue
        if action != "wait":
            for _ in range(10):
                status, _ = rp.terminate(a.pod_id)
                print(action, "terminate", status, flush=True)
                if status in (200, 202, 204, 404):
                    break
                time.sleep(10)
            raise SystemExit(0 if action == "terminate_done" else 3)


if __name__ == "__main__":
    main()
