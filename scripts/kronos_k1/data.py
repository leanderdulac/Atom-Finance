"""Snapshot loading, monthly origins and point-in-time eligibility for K1.

Research and paper only. ``eligible_for_live_trading`` is false.

No function here reads a row dated after the origin when it builds a context or a
baseline. Realised outcomes come from ``realized_log_returns`` and are used only
by the analysis stage. ``purged_origins`` drops origins whose realised window
overlaps the previous kept window, plus an embargo of sessions.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

HORIZONS = (5, 20)
MAX_CONTEXT = 512
MIN_CONTEXT = 256
DENSITY_WINDOW = 252
MIN_DENSITY = 0.95
ADV_WINDOW = 60
ADV_FLOOR_BRL = 200_000.0
JUMP_GUARD = 0.45
FIRST_ORIGIN = "2015-01-01"
LAST_ORIGIN = "2025-12-31"
EMBARGO_SESSIONS = 0


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Market:
    """Per-ticker arrays plus the market session calendar."""

    sessions: np.ndarray  # datetime64[ns], sorted union of all prints
    frames: dict[str, pd.DataFrame]  # ticker -> frame indexed by row, sorted by date

    @property
    def last_session(self) -> pd.Timestamp:
        return pd.Timestamp(self.sessions[-1])


def load_market(parquet: Path, manifest: Path | None = None, verify: bool = True) -> Market:
    parquet = Path(parquet)
    if verify:
        manifest = Path(manifest) if manifest else parquet.with_name("manifest.json")
        want = json.loads(manifest.read_text(encoding="utf-8"))["artifact"]["sha256"]
        got = sha256_file(parquet)
        if got != want:
            raise ValueError(f"snapshot sha256 mismatch: {got} != {want}")
    df = pd.read_parquet(parquet)
    df["date"] = pd.to_datetime(df["date"])
    frames = {tk: g.sort_values("date").reset_index(drop=True) for tk, g in df.groupby("ticker", sort=True)}
    sessions = np.sort(df["date"].unique())
    return Market(sessions=sessions, frames=frames)


def month_end_origins(market: Market, first: str = FIRST_ORIGIN, last: str = LAST_ORIGIN,
                      max_h: int = max(HORIZONS)) -> list[pd.Timestamp]:
    """Last market session of each month with at least ``max_h`` later sessions."""
    s = pd.Series(pd.to_datetime(market.sessions))
    ends = s.groupby([s.dt.year, s.dt.month]).max()
    pos = {pd.Timestamp(d): i for i, d in enumerate(s)}
    out = []
    for d in ends:
        d = pd.Timestamp(d)
        if pd.Timestamp(first) <= d <= pd.Timestamp(last) and pos[d] + max_h < len(s):
            out.append(d)
    return out


def session_index(market: Market, ts: pd.Timestamp) -> int:
    """Position of the last session on or before ``ts``."""
    return int(np.searchsorted(market.sessions, np.datetime64(ts), side="right") - 1)


@dataclass
class Context:
    ticker: str
    frame: pd.DataFrame  # last <= 512 rows up to and including the origin session
    adv: float


def eligible_contexts(market: Market, origin: pd.Timestamp, top_n: int = 100, max_context: int = MAX_CONTEXT,
                      min_context: int = MIN_CONTEXT) -> list[Context]:
    """Point-in-time universe at ``origin`` and each name's context window.

    Rules, all using rows <= origin: a print on the origin session; at least
    ``min_context`` rows; density >= 95% of the last 252 market sessions; median
    traded value over the last 60 market sessions >= R$ 200 mil; no close-to-close
    move >= 45% in the context (unadjusted corporate-action guard). Ranked by that
    ADV, top ``top_n``.
    """
    oi = session_index(market, origin)
    if oi < 0 or pd.Timestamp(market.sessions[oi]) != origin:
        raise ValueError(f"{origin} is not a market session")
    start_dens = pd.Timestamp(market.sessions[max(0, oi - DENSITY_WINDOW + 1)])
    start_adv = pd.Timestamp(market.sessions[max(0, oi - ADV_WINDOW + 1)])
    out: list[Context] = []
    for tk, g in market.frames.items():
        dates = g["date"].to_numpy()
        n = int(np.searchsorted(dates, np.datetime64(origin), side="right"))
        if n < min_context or dates[n - 1] != np.datetime64(origin):
            continue
        recent = dates[:n]
        dens = int((recent >= np.datetime64(start_dens)).sum()) / float(min(DENSITY_WINDOW, oi + 1))
        if dens < MIN_DENSITY:
            continue
        adv_rows = g["amount"].to_numpy()[:n][recent >= np.datetime64(start_adv)]
        adv = float(np.median(adv_rows)) if len(adv_rows) >= 20 else 0.0
        if adv < ADV_FLOOR_BRL:
            continue
        ctx = g.iloc[max(0, n - max_context):n]
        close = ctx["close"].to_numpy()
        if np.abs(close[1:] / close[:-1] - 1.0).max() >= JUMP_GUARD:
            continue
        if not np.isfinite(ctx[["open", "high", "low", "close", "volume", "amount"]].to_numpy()).all():
            continue
        out.append(Context(tk, ctx.reset_index(drop=True), adv))
    out.sort(key=lambda c: (-c.adv, c.ticker))
    return out[:top_n]


def close_on_or_before(g: pd.DataFrame, ts: pd.Timestamp) -> float:
    dates = g["date"].to_numpy()
    i = int(np.searchsorted(dates, np.datetime64(ts), side="right")) - 1
    return float("nan") if i < 0 else float(g["close"].to_numpy()[i])


def realized_log_returns(market: Market, ticker: str, origin: pd.Timestamp, horizons=HORIZONS) -> dict[int, float]:
    """log(P[t0+h sessions] / P[t0]); a name with no print on the target session carries its last close."""
    g = market.frames[ticker]
    oi = session_index(market, origin)
    p0 = close_on_or_before(g, origin)
    out = {}
    for h in horizons:
        if oi + h >= len(market.sessions):
            out[h] = float("nan")
            continue
        ph = close_on_or_before(g, pd.Timestamp(market.sessions[oi + h]))
        out[h] = float(np.log(ph / p0))
    return out


def past_stats(frame: pd.DataFrame, market: Market, origin: pd.Timestamp) -> dict[str, float]:
    """Baseline inputs from rows <= origin only: daily vol, daily mean, 12-1 momentum (log)."""
    close = frame["close"].to_numpy()
    r = np.diff(np.log(close))[-252:]
    oi = session_index(market, origin)
    g_dates = frame["date"].to_numpy()

    def px(k: int) -> float:
        j = max(0, oi - k)
        i = int(np.searchsorted(g_dates, market.sessions[j], side="right")) - 1
        return float("nan") if i < 0 else float(close[i])

    mom = float(np.log(px(21) / px(252))) if oi >= 252 else float("nan")
    return {"sigma_d": float(np.std(r, ddof=1)) if len(r) > 2 else float("nan"),
            "mu_d": float(np.mean(r)) if len(r) else float("nan"), "mom_12_1": mom}


def purged_origins(market: Market, origins: list[pd.Timestamp], horizon: int,
                   embargo: int = EMBARGO_SESSIONS) -> list[pd.Timestamp]:
    """Keep origins whose window (t0, t0+h] does not overlap the previous kept window.

    ``embargo`` adds that many idle sessions between the previous window end and the next origin.
    Zero-shot models fit nothing, so no label leaks between origins; the purge only removes
    overlapping realised returns, which would inflate t-statistics and Sharpe ratios.
    """
    kept: list[pd.Timestamp] = []
    last_end = -1
    for o in origins:
        oi = session_index(market, o)
        if kept and oi < last_end + embargo:
            continue
        kept.append(o)
        last_end = oi + horizon
    return kept
