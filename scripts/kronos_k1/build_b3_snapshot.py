"""Freeze a split-adjusted B3 daily OHLCV snapshot for the Kronos K1 evaluation.

Research and paper only. Places no orders. ``eligible_for_live_trading`` is false.

Source: B3 COTAHIST annual files (standard lot, BDI 02, cash market, TPMERC 010).
Adjustment: the ``b3-corporate-actions-v2`` rule of PR #70
(``corporate_actions.adjust_prints``): official chart ex-dates known on the ex-date,
reversal pairs dropped as bad prints, price-and-volume heuristic otherwise, and
anything else left in the return. Prices are back-adjusted for share factors only
(no dividend adjustment); share volume is scaled the other way. ``amount`` is the
traded value in BRL and is unaffected by a split.

Output: ``<out>/b3_daily_ohlcv.parquet`` and ``<out>/manifest.json`` (sha256 of
every artifact and of the inputs). Only the manifest is committed.

    python scripts/kronos_k1/build_b3_snapshot.py \
        --cotahist-dir data/net-net/cotahist \
        --corporate-actions backend/app/models/corporate_actions.py \
        --out /workspace/kronos-k1-data
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

SCHEMA = "kronos-k1-b3-daily/1.0"
FIRST_YEAR = 2013  # one extra year so the 2015 origins still see ~512 sessions of context
LAST_YEAR = 2025
ADV_FLOOR_BRL = 200_000.0  # same floor as the PR #67 equal-weight universe
ADV_WINDOW = 60
ADV_MIN_OBS = 20
MIN_ROWS = 300
TICKER_RE = re.compile(r"^[A-Z]{4}(3|4|5|6|11)$")
SPECIES_OK = {"ON", "PN", "PNA", "PNB", "PNC", "PND", "PNE", "PNF", "PNG", "UNT"}
EXPECTED_CA_SHA256 = "98ed156cb585f09478ea9fb2e5c8eb31432f0cf875af6a02c9ec3d029e5b1d7a"  # PR #70 @ b365ffc
RULE_VERSION = "b3-corporate-actions-v2"
OUT_COLS = ["ticker", "date", "open", "high", "low", "close", "volume", "amount", "trades", "adj_source"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_corporate_actions(path: Path):
    spec = importlib.util.spec_from_file_location("corporate_actions_pr70", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["corporate_actions_pr70"] = mod
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def load_splits_json(ca, path: Path) -> dict:
    """Committed chart split calendar (ex-date ordinal, share factor new/old) -> official events per ticker."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))["splits"]
    return {tk: ca.events_from_chart_splits(tk, [(int(o), float(f)) for o, f in rows]) for tk, rows in raw.items()}


def content_sha256(df: pd.DataFrame) -> str:
    """Hash of the table values, independent of the parquet writer version."""
    h = hashlib.sha256()
    h.update("|".join(df.columns).encode())
    h.update("\n".join(df["ticker"].astype(str)).encode())
    for col in ("date", "open", "high", "low", "close", "volume", "amount", "trades"):
        h.update(np.ascontiguousarray(df[col].to_numpy()).tobytes())
    h.update("\n".join(df["adj_source"].astype(str)).encode())
    return h.hexdigest()


def parse_line(raw: str) -> tuple | None:
    """COTAHIST record 01, standard lot, cash market, ON/PN/UNT. Prices in reais."""
    if len(raw) < 188 or raw[0:2] != "01" or raw[10:12] != "02" or raw[24:27] != "010":
        return None
    ticker = raw[12:24].strip().upper()
    if not TICKER_RE.match(ticker):
        return None
    species = raw[39:49].strip().split(" ")[0].upper()
    if species not in SPECIES_OK:
        return None
    try:
        ordinal = datetime.strptime(raw[2:10], "%Y%m%d").date().toordinal()
        o = int(raw[56:69]) / 100.0
        h = int(raw[69:82]) / 100.0
        low = int(raw[82:95]) / 100.0
        c = int(raw[108:121]) / 100.0
        trades = int(raw[147:152].strip() or 0)
        qty = int(raw[152:170])
        amt = int(raw[170:188]) / 100.0
    except ValueError:
        return None
    if min(o, h, low, c) <= 0 or qty <= 0:
        return None
    return ordinal, ticker, o, h, low, c, float(qty), amt, float(trades)


def read_cotahist(cache: Path, first: int, last: int) -> pd.DataFrame:
    rows: list[tuple] = []
    for year in range(first, last + 1):
        path = Path(cache) / f"COTAHIST_A{year}.ZIP"
        with zipfile.ZipFile(path) as archive:
            name = archive.namelist()[0]
            with archive.open(name) as fh:
                for line in fh:
                    raw = line.decode("latin-1")
                    if raw[10:12] != "02":
                        continue
                    rec = parse_line(raw)
                    if rec is not None:
                        rows.append(rec)
        print(f"read {path.name}: {len(rows)} rows so far", flush=True)
    df = pd.DataFrame(rows, columns=["ordinal", "ticker", "open", "high", "low", "close", "qty", "amount", "trades"])
    df = df.drop_duplicates(["ticker", "ordinal"], keep="last").sort_values(["ticker", "ordinal"])
    return df.reset_index(drop=True)


def adjust_ticker(ca, tk: str, g: pd.DataFrame, official) -> tuple[pd.DataFrame, list[dict]]:
    """Back-adjust one ticker with the PR #70 rule and drop its bad prints."""
    dates = g["ordinal"].to_numpy(np.int64)
    close = g["close"].to_numpy(float)
    bid = g["close"].to_numpy(float)  # book not needed here; the rule only reads close and qty
    qty = g["qty"].to_numpy(float)
    adj = ca.adjust_prints(dates, close, bid, bid, qty, g["amount"].to_numpy(float), ticker=tk, official=official)
    factor = np.asarray(adj.share_factor, dtype=float)
    source = np.asarray(adj.source, dtype=object)
    # price multiplier for session t: product over later sessions i>t of 1/factor[i]
    inv = 1.0 / factor
    rev = np.cumprod(inv[::-1])[::-1]
    mult = np.ones_like(rev)
    mult[:-1] = rev[1:]
    out = g.copy()
    for col in ("open", "high", "low", "close"):
        out[col] = g[col].to_numpy(float) * mult
    out["volume"] = qty / mult
    out["adj_source"] = source
    keep = source != "bad_print"
    audit = [dict(a) for a in adj.audit]
    out = out[keep]
    hi = out[["open", "high", "low", "close"]].max(axis=1)
    lo = out[["open", "high", "low", "close"]].min(axis=1)
    out["high"], out["low"] = hi, lo
    return out, audit


def pa_version() -> str:
    import pyarrow
    return pyarrow.__version__


def adv_filter(df: pd.DataFrame) -> set[str]:
    keep = set()
    for tk, g in df.groupby("ticker", sort=False):
        if len(g) < MIN_ROWS:
            continue
        adv = g["amount"].rolling(ADV_WINDOW, min_periods=ADV_MIN_OBS).median()
        if float(np.nanmax(adv.to_numpy())) >= ADV_FLOOR_BRL:
            keep.add(tk)
    return keep


def build(args: argparse.Namespace) -> dict:
    ca_path = Path(args.corporate_actions)
    ca_sha = sha256_file(ca_path)
    if ca_sha != EXPECTED_CA_SHA256 and not args.allow_other_rule:
        raise SystemExit(f"corporate_actions.py sha256 {ca_sha} differs from the PR #70 pin {EXPECTED_CA_SHA256}")
    ca = load_corporate_actions(ca_path)
    official_all = load_splits_json(ca, Path(args.splits_json))
    raw = read_cotahist(Path(args.cotahist_dir), args.first_year, args.last_year)
    pieces, audits = [], []
    for tk, g in raw.groupby("ticker", sort=True):
        if len(g) < 2:
            continue
        piece, audit = adjust_ticker(ca, tk, g.reset_index(drop=True), official_all.get(tk, ()))
        pieces.append(piece)
        audits.extend(audit)
    df = pd.concat(pieces, ignore_index=True)
    keep = adv_filter(df)
    df = df[df["ticker"].isin(keep)].copy()
    df["date"] = pd.to_datetime(df["ordinal"].map(date.fromordinal))
    df = df[OUT_COLS].sort_values(["ticker", "date"]).reset_index(drop=True)
    for col in ("open", "high", "low", "close", "volume", "amount"):
        df[col] = df[col].astype("float64")
    df["trades"] = df["trades"].astype("int32")
    df["adj_source"] = df["adj_source"].astype("category")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pq_path = out / "b3_daily_ohlcv.parquet"
    df.to_parquet(pq_path, index=False, compression="zstd")
    srcs = df["adj_source"].astype(str).value_counts().to_dict()
    inputs = {}
    for year in range(args.first_year, args.last_year + 1):
        p = Path(args.cotahist_dir) / f"COTAHIST_A{year}.ZIP"
        inputs[p.name] = sha256_file(p)
    manifest = {
        "schema": SCHEMA,
        "purpose": "Kronos K1 zero-shot out-of-sample evaluation. Research only.",
        "eligible_for_live_trading": False,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": "B3 COTAHIST annual files, BDI 02, TPMERC 010, ON/PN/UNT tickers",
        "adjustment_rule": RULE_VERSION,
        "adjustment_module": {"path": "backend/app/models/corporate_actions.py (PR #70, commit b365ffc)", "sha256": ca_sha},
        "adjustment_note": "share-factor back-adjustment only; no dividend adjustment; bad prints dropped",
        "universe_rule": f"tickers matching {TICKER_RE.pattern}, >= {MIN_ROWS} sessions, trailing-{ADV_WINDOW}d median traded value >= R$ {ADV_FLOOR_BRL:,.0f} at least once",
        "first_date": df["date"].min().date().isoformat(),
        "last_date": df["date"].max().date().isoformat(),
        "rows": int(len(df)),
        "tickers": int(df["ticker"].nunique()),
        "ticker_list": sorted(df["ticker"].unique().tolist()),
        "adj_source_counts": {k: int(v) for k, v in srcs.items()},
        "jump_audit_rows": len(audits),
        "artifact": {"file": pq_path.name, "bytes": pq_path.stat().st_size, "sha256": sha256_file(pq_path),
                     "content_sha256": content_sha256(df), "writer": f"pyarrow {pa_version()}"},
        "chart_splits_file": {"path": "scripts/kronos_k1/data/chart_splits.json", "sha256": sha256_file(Path(args.splits_json))},
        "input_cotahist_sha256": inputs,
        "chart_splits_tickers": len(official_all),
        "cotahist_url_pattern": "https://bvmf.bmfbovespa.com.br/InstDados/SerHist/COTAHIST_A{year}.ZIP",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    return manifest


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cotahist-dir", required=True)
    ap.add_argument("--splits-json", default=str(Path(__file__).with_name("data") / "chart_splits.json"))
    ap.add_argument("--corporate-actions", default="backend/app/models/corporate_actions.py")
    ap.add_argument("--out", required=True)
    ap.add_argument("--first-year", type=int, default=FIRST_YEAR)
    ap.add_argument("--last-year", type=int, default=LAST_YEAR)
    ap.add_argument("--allow-other-rule", action="store_true")
    m = build(ap.parse_args())
    print(json.dumps({k: m[k] for k in ("rows", "tickers", "first_date", "last_date", "artifact")}, indent=1))


if __name__ == "__main__":
    main()
