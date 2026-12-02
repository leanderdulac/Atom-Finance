"""Boot entrypoint for the K1 pod: fetch the frozen snapshot, run the job, serve the results.

Research and paper only. ``eligible_for_live_trading`` is false. No order is sent.

Environment (set by the owner at pod creation; never printed):
    K1_TOKEN             serve token, at least 24 characters (required)
    K1_SNAPSHOT_URL      where to fetch b3_daily_ohlcv.parquet (required unless the file is already present)
    K1_SNAPSHOT_SHA256   expected sha256; must equal the committed manifest (required)
    K1_MAX_HOURS         wall-clock budget for the whole job, default 4.5 and never above 4.75
    K1_SERVE_GRACE_MIN   minutes to keep serving results after the job ends, default 30
    K1_MODELS, K1_TOP_N, K1_SAMPLES, K1_AMP, K1_MAX_ORIGINS   optional overrides (0 origins = all)

State machine in ``status.json``: booting, downloading, running, analyzing, results_ready or failed.
The box-side watchdog (``watchdog.py``) is the authoritative stop at 5 h. This process also stops its
own compute at the budget, writes the results it has, and exits after the grace period.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
import traceback
import urllib.request
from pathlib import Path

from . import analyze as A
from . import run_forecasts as F
from . import server as S

WORK = Path(os.environ.get("K1_WORK", "/workspace/k1-run"))
MANIFEST_IN_REPO = Path(__file__).resolve().parents[2] / "docs" / "reports" / "kronos-b3" / "snapshot-manifest.json"
HARD_MAX_HOURS = 4.75
ANALYSIS_RESERVE_S = 900


def set_state(state: str, **extra) -> None:
    p = WORK / "status.json"
    cur = json.loads(p.read_text()) if p.exists() else {}
    cur.update({"state": state, "updated": time.time(), **extra})
    F.atomic_json(p, cur)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_snapshot(url: str, want_sha: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST_IN_REPO.read_text(encoding="utf-8"))
    if manifest["artifact"]["sha256"] != want_sha:
        raise SystemExit("K1_SNAPSHOT_SHA256 does not match the committed manifest")
    if not dest.exists() or sha256_file(dest) != want_sha:
        tmp = dest.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=300) as r, tmp.open("wb") as fh:
            shutil.copyfileobj(r, fh)
        if sha256_file(tmp) != want_sha:
            tmp.unlink(missing_ok=True)
            raise SystemExit("downloaded snapshot sha256 mismatch")
        tmp.replace(dest)
    shutil.copy(MANIFEST_IN_REPO, dest.with_name("manifest.json"))
    return dest


def self_terminate() -> None:
    """Best effort. The pod's own id and a pod-scoped key may be injected by the platform; unverified."""
    pid, key = os.environ.get("RUNPOD_POD_ID"), os.environ.get("RUNPOD_API_KEY")
    if not (pid and key):
        return
    try:
        req = urllib.request.Request(f"https://api.runpod.io/v2/pods/{pid}", method="DELETE",
                                     headers={"Authorization": f"Bearer {key}"})
        urllib.request.urlopen(req, timeout=30).read()
    except Exception:
        pass


def main() -> int:
    t0 = time.time()
    WORK.mkdir(parents=True, exist_ok=True)
    max_h = min(float(os.environ.get("K1_MAX_HOURS", "4.5")), HARD_MAX_HOURS)
    grace = float(os.environ.get("K1_SERVE_GRACE_MIN", "30")) * 60.0
    set_state("booting", max_hours=max_h, started=t0)
    httpd = S.serve(WORK, int(os.environ.get("K1_PORT", "8000")), os.environ.get("K1_TOKEN", ""))
    try:
        set_state("downloading")
        snap = fetch_snapshot(os.environ.get("K1_SNAPSHOT_URL", ""), os.environ.get("K1_SNAPSHOT_SHA256", ""),
                              WORK / "snapshot" / "b3_daily_ohlcv.parquet")
        shutil.copy(snap.with_name("manifest.json"), WORK / "snapshot_manifest.json")
        import torch
        set_state("running", torch=torch.__version__, cuda=str(torch.version.cuda), cuda_available=torch.cuda.is_available(),
                  gpu=torch.cuda.get_device_name(0) if torch.cuda.is_available() else None)
        args = F.build_parser().parse_args([
            "--snapshot", str(snap), "--out", str(WORK), "--models", os.environ.get("K1_MODELS", "mini,small,base"),
            "--top-n", os.environ.get("K1_TOP_N", "100"), "--samples", os.environ.get("K1_SAMPLES", "20"),
            "--amp", os.environ.get("K1_AMP", ""), "--max-origins", os.environ.get("K1_MAX_ORIGINS", "0"),
            "--max-seconds", str(max(60.0, max_h * 3600.0 - ANALYSIS_RESERVE_S - (time.time() - t0)))])
        F.run(args)
        set_state("analyzing")
        A.analyze(A.build_parser().parse_args(["--snapshot", str(snap), "--out", str(WORK),
                                               "--models", os.environ.get("K1_MODELS", "mini,small,base")]))
        set_state("results_ready", finished=time.time(), wall_hours=round((time.time() - t0) / 3600.0, 3))
        rc = 0
    except BaseException as exc:  # noqa: BLE001 - report any failure through status, then keep serving the logs
        (WORK / "entrypoint.log").write_text(traceback.format_exc().replace(os.environ.get("K1_TOKEN", "\0"), "***"))
        set_state("failed", error=type(exc).__name__)
        rc = 1
    deadline = time.time() + grace
    while time.time() < deadline:
        time.sleep(5)
    httpd.shutdown()
    self_terminate()
    return rc


if __name__ == "__main__":
    sys.exit(main())
