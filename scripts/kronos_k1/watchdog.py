"""Box-side watchdog for the K1 pod. Terminates the pod at the hard cap or when the run is done.

Research and paper only. It is the authoritative stop; the in-pod entrypoint also stops itself.
Run it from the box before, or immediately after, the pod is created, and leave it running.

    python -m scripts.kronos_k1.watchdog --pod-id <id> --created-epoch <unix> [--cap-hours 5]

Design:
  * every 30 s list pods; if the pod is gone, exit;
  * if ``now - created > cap`` terminate (retry up to 10 times) and exit non-zero;
  * if the pod served ``status.state`` in ``done_states`` for ``grace`` seconds, terminate;
  * never touches a pod named ql-b1, ql-b2 or ql-b3 (the client raises);
  * it never prints the API key or the serve token.
"""

from __future__ import annotations

import argparse
import time
import urllib.request

from .runpod_client import HARD_CAP_HOURS, ProtectedPodError, Runpod


def decide(now: float, created: float, cap_hours: float, state: str | None, done_since: float | None,
           grace_s: float, done_states=("results_ready", "failed")) -> str:
    """Pure decision: 'terminate_cap', 'terminate_done' or 'wait'."""
    if now - created >= cap_hours * 3600.0:
        return "terminate_cap"
    if state in done_states and done_since is not None and now - done_since >= grace_s:
        return "terminate_done"
    return "wait"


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
    ap.add_argument("--created-epoch", type=float, required=True)
    ap.add_argument("--cap-hours", type=float, default=HARD_CAP_HOURS)
    ap.add_argument("--price-per-hour", type=float, default=0.0, help="with --usd-cap, shortens the time cap")
    ap.add_argument("--usd-cap", type=float, default=0.0, help="total spend ceiling in US$")
    ap.add_argument("--grace-seconds", type=float, default=900.0, help="after results_ready, keep the pod this long for download")
    ap.add_argument("--status-url", default="")
    ap.add_argument("--token-file", default="")
    ap.add_argument("--key-path", default="/home/box/.secrets/runpod_api_key")
    a = ap.parse_args()
    if a.cap_hours > HARD_CAP_HOURS:
        raise SystemExit(f"cap above the {HARD_CAP_HOURS} h hard limit")
    if a.price_per_hour > 0 and a.usd_cap > 0:
        a.cap_hours = min(a.cap_hours, a.usd_cap / a.price_per_hour)
    print(f"cap hours {a.cap_hours:.3f}", flush=True)
    rp = Runpod(a.key_path)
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
