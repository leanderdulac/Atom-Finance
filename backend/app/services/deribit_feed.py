"""Keyless Deribit options data: chain snapshots and IV surfaces.

Public endpoints only (no key): book summary by currency, index price,
tradingview chart history. HTTP errors and empty payloads are logged as
warnings and become empty results — this module does not raise for
upstream failures. Invalid caller arguments still raise ValueError.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DERIBIT_API = "https://www.deribit.com/api/v2/public"
SUPPORTED_COINS = frozenset({"BTC", "ETH", "SOL"})

_MONTHS = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
           "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12}
_NAME_RE = re.compile(r"^([A-Z]+)-(\d{1,2})([A-Z]{3})(\d{2})-([\d.]+)-([CP])$")

_HEADERS = {"Accept": "application/json",
            "User-Agent": "ATOM-Finance research/0.1 (public market data)"}


@dataclass(frozen=True)
class OptionQuote:
    """Normalized Deribit book-summary row."""

    instrument: str
    expiry_T: float
    strike: float
    side: str  # C or P
    mark_iv: float
    bid: float | None
    ask: float | None
    open_interest: float
    volume24: float


def parse_instrument(name: str, *, as_of: datetime | None = None) -> tuple[float, float, str]:
    """BTC-22NOV26-50000-C -> (T_years, strike, side). Raises ValueError."""
    m = _NAME_RE.match((name or "").strip().upper())
    if not m:
        raise ValueError(f"Unknown Deribit instrument {name!r}")
    _, dd, mon, yy, strike, side = m.groups()
    ref = as_of or datetime.now(UTC)
    exp = datetime(2000 + int(yy), _MONTHS[mon], int(dd), tzinfo=UTC)
    T = max((exp - ref).total_seconds() / 365.25 / 86400, 0.0)
    return T, float(strike), side


def parse_chain_summary(payload: Any) -> list[OptionQuote]:
    """Parse get_book_summary_by_currency result into quotes. Drops junk."""
    rows = payload if isinstance(payload, list) else []
    out: list[OptionQuote] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        try:
            T, K, side = parse_instrument(str(r.get("instrument_name", "")))
            raw_iv = r.get("mark_iv")
            if raw_iv is None:
                continue
            iv = float(raw_iv)
        except (ValueError, TypeError):
            continue
        if not (0 < iv <= 500):
            continue
        try:
            bid = float(r["bid_price"]) if r.get("bid_price") not in (None, "") else None
            ask = float(r["ask_price"]) if r.get("ask_price") not in (None, "") else None
        except (TypeError, ValueError):
            bid = ask = None
        try:
            oi = float(r.get("open_interest") or 0.0)
            vol = float(r.get("volume") or 0.0)
        except (TypeError, ValueError):
            oi = vol = 0.0
        out.append(OptionQuote(str(r["instrument_name"]), T, K, side, iv, bid, ask, oi, vol))
    return out


async def _get(client: httpx.AsyncClient, path: str, params: dict) -> Any | None:
    try:
        resp = await client.get(f"{DERIBIT_API}{path}", params=params, headers=_HEADERS)
        resp.raise_for_status()
        body = resp.json()
    except Exception as exc:
        logger.warning("Deribit %s failed: %s", path, str(exc)[:120])
        return None
    if not isinstance(body, dict) or "result" not in body:
        logger.warning("Deribit %s: unexpected payload", path)
        return None
    return body["result"]


async def fetch_chain(coin: str, *, client: httpx.AsyncClient) -> list[OptionQuote]:
    """Full live option chain for BTC/ETH/SOL. Empty list on upstream failure."""
    coin = coin.strip().upper()
    if coin not in SUPPORTED_COINS:
        raise ValueError(f"Unsupported coin {coin!r} (BTC|ETH|SOL)")
    payload = await _get(client, "/get_book_summary_by_currency",
                         {"currency": coin, "kind": "option"})
    if payload is None:
        return []
    return parse_chain_summary(payload)


async def fetch_index(coin: str, *, client: httpx.AsyncClient) -> float | None:
    """Deribit index price (underlying). None on upstream failure."""
    coin = coin.strip().upper()
    if coin not in SUPPORTED_COINS:
        raise ValueError(f"Unsupported coin {coin!r} (BTC|ETH|SOL)")
    payload = await _get(client, "/get_index_price", {"index_name": f"{coin.lower()}_usd"})
    if not isinstance(payload, dict):
        return None
    try:
        return float(payload["index_price"])
    except (TypeError, ValueError, KeyError):
        logger.warning("Deribit index price: unexpected payload for %s", coin)
        return None


def build_surface(quotes: list[OptionQuote], spot: float) -> dict[str, Any]:
    """Group quotes into per-expiry (T, K, side, iv, oi) smile buckets."""
    if spot <= 0:
        raise ValueError("spot must be positive")
    grid: dict[float, dict[str, Any]] = {}
    for q in quotes:
        key = round(q.expiry_T, 4)
        b = grid.setdefault(key, {"T": key, "points": []})
        b["points"].append({"K": q.strike, "side": q.side, "iv": q.mark_iv,
                            "bid": q.bid, "ask": q.ask,
                            "oi": q.open_interest, "vol24": q.volume24})
    for b in grid.values():
        b["points"].sort(key=lambda p: p["K"])
    return {"spot": spot, "fetched_at": datetime.now(UTC).isoformat(),
            "expiries": sorted(grid.values(), key=lambda b: b["T"])}
