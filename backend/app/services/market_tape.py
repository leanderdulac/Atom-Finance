"""Read-only quote strip for the shell.

One short-lived snapshot, then the last good print. A failed provider never
raises: the row stays on the tape as ``atrasado`` or ``indisponivel``.
Prices are public reads. Nothing here can place an order.
"""
from __future__ import annotations

import asyncio
import logging
import math
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.cache import Cache
from app.services.binance_service import BinanceService
from app.services.brapi_service import BrapiService
from app.services.data_fetcher import DataFetcher

logger = logging.getLogger(__name__)

SNAPSHOT_KEY = "market_tape:snapshot:v1"
LAST_KEY = "market_tape:last:v1"
SNAPSHOT_TTL = 45
LAST_TTL = 24 * 60 * 60
ASSEMBLE_TIMEOUT_S = 12.0
_PROVIDER_TIMEOUT_S = 8.0

Kind = Literal["index", "equity", "crypto"]
Currency = Literal["BRL", "USD", "PTS"]
Status = Literal["atual", "atrasado", "indisponivel"]

# Constituents of the Ibovespa book the app already studies, in that order.
# test_market_tape locks this tuple to IBOVESPA_ASSETS so a new name shows up here.
EQUITY_TICKERS: tuple[str, ...] = (
    "PETR4",
    "VALE3",
    "ITUB4",
    "BBDC4",
    "ABEV3",
    "WEGE3",
    "RENT3",
    "BBAS3",
    "RDOR3",
    "HAPV3",
    "PRIO3",
    "GGBR4",
    "CSAN3",
    "JBSS32",
    "MGLU3",
    "LREN3",
    "SUZB3",
    "CSNA3",
)

# Ids that already have a paper-operation page. Locked to ready_operation.UNIVERSE.
PAPER_ASSET_IDS = frozenset({"PETR4", "VALE3", "ITUB4", "BBDC4", "WEGE3", "BTC", "ETH", "SOL"})

_EQUITY_LABELS: dict[str, str] = {
    "PETR4": "Petrobras",
    "VALE3": "Vale",
    "ITUB4": "Itaú",
    "BBDC4": "Bradesco",
    "ABEV3": "Ambev",
    "WEGE3": "WEG",
    "RENT3": "Localiza",
    "BBAS3": "Banco do Brasil",
    "RDOR3": "Rede D'Or",
    "HAPV3": "Hapvida",
    "PRIO3": "PRIO",
    "GGBR4": "Gerdau",
    "CSAN3": "Cosan",
    "JBSS32": "JBS",
    "MGLU3": "Magazine Luiza",
    "LREN3": "Lojas Renner",
    "SUZB3": "Suzano",
    "CSNA3": "CSN",
}

_YAHOO_SLOTS = threading.BoundedSemaphore(4)
_NOTE = "Cotações públicas para leitura. Podem atrasar. Não são recomendação nem ordem."


@dataclass(frozen=True)
class TapeSpec:
    symbol: str
    label: str
    kind: Kind
    currency: Currency
    asset_id: str | None
    brapi: str | None
    yahoo: str | None
    binance: str | None


def _build_specs() -> tuple[TapeSpec, ...]:
    rows: list[TapeSpec] = [
        TapeSpec("IBOV", "Ibovespa", "index", "PTS", None, None, "^BVSP", None),
    ]
    for ticker in EQUITY_TICKERS:
        rows.append(
            TapeSpec(
                symbol=ticker,
                label=_EQUITY_LABELS.get(ticker, ticker),
                kind="equity",
                currency="BRL",
                asset_id=ticker if ticker in PAPER_ASSET_IDS else None,
                brapi=ticker,
                yahoo=f"{ticker}.SA",
                binance=None,
            )
        )
    for symbol, label, yahoo, binance in (
        ("BTC", "Bitcoin", "BTC-USD", "BTCUSDT"),
        ("ETH", "Ethereum", "ETH-USD", "ETHUSDT"),
        ("SOL", "Solana", "SOL-USD", "SOLUSDT"),
    ):
        rows.append(
            TapeSpec(
                symbol=symbol,
                label=label,
                kind="crypto",
                currency="USD",
                asset_id=symbol,
                brapi=None,
                yahoo=yahoo,
                binance=binance,
            )
        )
    return tuple(rows)


SPECS: tuple[TapeSpec, ...] = _build_specs()


def _num(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(number):
        return None
    return number


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat()


def fetch_brapi(tickers: list[str]) -> dict[str, Any]:
    try:
        result = BrapiService.get_quotes_batch(tickers)
    except Exception:
        logger.warning("tape brapi failed", exc_info=True)
        return {}
    return result if isinstance(result, dict) else {}


async def fetch_binance(symbols: list[str]) -> dict[str, Any]:
    try:
        result = await BinanceService.get_24h_tickers(symbols)
    except Exception:
        logger.warning("tape binance failed", exc_info=True)
        return {}
    return result if isinstance(result, dict) else {}


def fetch_yahoo(symbol: str) -> dict[str, Any] | None:
    try:
        result = DataFetcher.get_quote(symbol)
    except Exception:
        logger.warning("tape yahoo failed for %s", symbol)
        return None
    return result if isinstance(result, dict) else None


def _parse_quote(raw: object) -> tuple[float, float | None] | None:
    if not isinstance(raw, dict):
        return None
    price = _num(raw.get("price"))
    if price is None or price <= 0:
        return None
    change = _num(raw.get("change_pct"))
    if change is not None:
        change = round(change, 4)
    return round(price, 8), change


def _read_last() -> dict[str, Any]:
    try:
        raw = Cache.get(LAST_KEY)
    except Exception:
        logger.warning("tape last-known read failed", exc_info=True)
        return {}
    return raw if isinstance(raw, dict) else {}


def _write_last(payload: dict[str, Any]) -> None:
    try:
        Cache.set(LAST_KEY, payload, ex=LAST_TTL)
    except Exception:
        logger.warning("tape last-known write failed", exc_info=True)


def _cache_snapshot(payload: dict[str, Any]) -> None:
    try:
        Cache.set(SNAPSHOT_KEY, payload, ex=SNAPSHOT_TTL)
    except Exception:
        logger.warning("tape snapshot write failed", exc_info=True)


def _item(
    spec: TapeSpec,
    price: float | None,
    change_pct: float | None,
    source: str | None,
    as_of: str | None,
    status: Status,
) -> dict[str, Any]:
    return {
        "symbol": spec.symbol,
        "label": spec.label,
        "kind": spec.kind,
        "currency": spec.currency,
        "asset_id": spec.asset_id,
        "price": price,
        "change_pct": change_pct,
        "source": source,
        "as_of": as_of,
        "status": status,
    }


def _envelope(moment: datetime, items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "as_of": _iso(moment),
        "eligible_for_live_trading": False,
        "note": _NOTE,
        "items": items,
    }


def _from_primary(
    spec: TapeSpec,
    brapi: dict[str, Any],
    binance: dict[str, Any],
) -> tuple[float, float | None, str] | None:
    if spec.brapi:
        parsed = _parse_quote(brapi.get(spec.brapi) or brapi.get(spec.brapi.upper()))
        if parsed:
            return parsed[0], parsed[1], "brapi"
    if spec.binance:
        parsed = _parse_quote(binance.get(spec.binance))
        if parsed:
            return parsed[0], parsed[1], "binance"
    return None


def _stale_item(spec: TapeSpec, previous: object) -> dict[str, Any] | None:
    if not isinstance(previous, dict):
        return None
    parsed = _parse_quote(previous)
    if parsed is None:
        return None
    source = previous.get("source")
    as_of = previous.get("as_of")
    return _item(
        spec,
        parsed[0],
        parsed[1],
        source if isinstance(source, str) and source else None,
        as_of if isinstance(as_of, str) and as_of else None,
        "atrasado",
    )


def _rows_from_book(last: dict[str, Any], fresh: dict[str, tuple[float, float | None, str]], moment: datetime) -> list[dict[str, Any]]:
    stamped = _iso(moment)
    items: list[dict[str, Any]] = []
    for spec in SPECS:
        hit = fresh.get(spec.symbol)
        if hit is not None:
            price, change, source = hit
            items.append(_item(spec, price, change, source, stamped, "atual"))
            continue
        stale = _stale_item(spec, last.get(spec.symbol))
        items.append(stale if stale is not None else _item(spec, None, None, None, None, "indisponivel"))
    return items


async def _yahoo_for(specs: list[TapeSpec]) -> dict[str, tuple[float, float | None, str]]:
    wanted = [spec for spec in specs if spec.yahoo]

    async def one(spec: TapeSpec) -> tuple[str, tuple[float, float | None, str] | None]:
        yahoo = spec.yahoo
        assert yahoo is not None

        def limited() -> dict[str, Any] | None:
            with _YAHOO_SLOTS:
                return fetch_yahoo(yahoo)

        try:
            raw = await asyncio.wait_for(asyncio.to_thread(limited), timeout=_PROVIDER_TIMEOUT_S)
        except Exception:
            raw = None
        parsed = _parse_quote(raw)
        if parsed is None:
            return spec.symbol, None
        return spec.symbol, (parsed[0], parsed[1], "yfinance")

    pairs = await asyncio.gather(*(one(spec) for spec in wanted))
    found: dict[str, tuple[float, float | None, str]] = {}
    missed = 0
    for symbol, hit in pairs:
        if hit is None:
            missed += 1
            continue
        found[symbol] = hit
    if missed:
        logger.warning("tape yahoo missed %s of %s symbols", missed, len(wanted))
    return found


async def _assemble(moment: datetime) -> dict[str, Any]:
    brapi_symbols = [spec.brapi for spec in SPECS if spec.brapi]
    binance_symbols = [spec.binance for spec in SPECS if spec.binance]

    async def brapi_call() -> dict[str, Any]:
        if not brapi_symbols:
            return {}
        try:
            return await asyncio.wait_for(asyncio.to_thread(fetch_brapi, brapi_symbols), timeout=_PROVIDER_TIMEOUT_S)
        except Exception:
            logger.warning("tape brapi failed", exc_info=True)
            return {}

    async def binance_call() -> dict[str, Any]:
        if not binance_symbols:
            return {}
        try:
            return await asyncio.wait_for(fetch_binance(binance_symbols), timeout=_PROVIDER_TIMEOUT_S)
        except Exception:
            logger.warning("tape binance failed", exc_info=True)
            return {}

    brapi, binance = await asyncio.gather(brapi_call(), binance_call())
    fresh: dict[str, tuple[float, float | None, str]] = {}
    for spec in SPECS:
        hit = _from_primary(spec, brapi, binance)
        if hit is not None:
            fresh[spec.symbol] = hit
    missing = [spec for spec in SPECS if spec.symbol not in fresh and spec.yahoo]
    fresh.update(await _yahoo_for(missing))

    last = _read_last()
    if fresh:
        merged = dict(last)
        stamped = _iso(moment)
        for symbol, (price, change, source) in fresh.items():
            merged[symbol] = {"price": price, "change_pct": change, "source": source, "as_of": stamped}
        _write_last(merged)
        last = merged
    return _envelope(moment, _rows_from_book(last, fresh, moment))


def _fallback_envelope(moment: datetime) -> dict[str, Any]:
    last = _read_last()
    return _envelope(moment, _rows_from_book(last, {}, moment))


async def load_tape(now: datetime | None = None) -> dict[str, Any]:
    """Return the cached strip, or rebuild it. Always a 200-shaped payload."""
    try:
        cached = Cache.get(SNAPSHOT_KEY)
    except Exception:
        cached = None
    if isinstance(cached, dict) and isinstance(cached.get("items"), list) and cached.get("eligible_for_live_trading") is False:
        return cached
    moment = now or datetime.now(UTC)
    try:
        payload = await asyncio.wait_for(_assemble(moment), timeout=ASSEMBLE_TIMEOUT_S)
    except Exception:
        logger.warning("tape assemble fell back to last known", exc_info=True)
        payload = _fallback_envelope(moment)
    payload["eligible_for_live_trading"] = False
    _cache_snapshot(payload)
    return payload
