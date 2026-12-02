"""Quote strip: live rows, last-known fallback, and a page that still renders."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.tape import router
from app.core.cache import Cache
from app.core.limiter import limiter
from app.core.security import get_current_user
from app.services import market_tape
from app.services.market_tape import (
    EQUITY_TICKERS,
    LAST_KEY,
    PAPER_ASSET_IDS,
    SNAPSHOT_KEY,
    SPECS,
    load_tape,
)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    Cache.delete(SNAPSHOT_KEY)
    Cache.delete(LAST_KEY)
    monkeypatch.setattr(market_tape, "fetch_brapi", lambda tickers: {})
    async def _no_binance(symbols):
        return {}
    monkeypatch.setattr(market_tape, "fetch_binance", _no_binance)
    monkeypatch.setattr(market_tape, "fetch_yahoo", lambda symbol: None)
    yield
    Cache.delete(SNAPSHOT_KEY)
    Cache.delete(LAST_KEY)


@pytest.fixture
def client():
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(router, prefix="/api/market-data")
    app.dependency_overrides[get_current_user] = lambda: "alice"
    return TestClient(app)


def _keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


def _live(monkeypatch, *, brapi=None, binance=None, yahoo=None, yahoo_calls=None):
    def brapi_fn(tickers):
        book = {} if brapi is None else brapi
        return {ticker: book[ticker] for ticker in tickers if ticker in book}

    async def binance_fn(symbols):
        book = {} if binance is None else binance
        return {symbol: book[symbol] for symbol in symbols if symbol in book}

    def yahoo_fn(symbol):
        if yahoo_calls is not None:
            yahoo_calls.append(symbol)
        book = {} if yahoo is None else yahoo
        return book.get(symbol)

    monkeypatch.setattr(market_tape, "fetch_brapi", brapi_fn)
    monkeypatch.setattr(market_tape, "fetch_binance", binance_fn)
    monkeypatch.setattr(market_tape, "fetch_yahoo", yahoo_fn)


def _brapi_book():
    return {ticker: {"price": 10 + index, "change_pct": -1.5 if index % 2 else 2.25} for index, ticker in enumerate(EQUITY_TICKERS)}


def _binance_book():
    return {
        "BTCUSDT": {"price": 85000.5, "change_pct": 1.25},
        "ETHUSDT": {"price": 3200.0, "change_pct": -0.4},
        "SOLUSDT": {"price": 150.25, "change_pct": 3.5},
    }


def test_universe_matches_the_books_the_app_already_studies():
    from app.models.ibovespa import IBOVESPA_ASSETS
    from app.models.ready_operation import UNIVERSE

    assert [row["ticker"] for row in IBOVESPA_ASSETS] == list(EQUITY_TICKERS)
    ready = [row["id"] for row in UNIVERSE]
    assert ready == ["PETR4", "VALE3", "ITUB4", "BBDC4", "WEGE3", "BTC", "ETH", "SOL"]
    assert PAPER_ASSET_IDS == set(ready)
    symbols = [spec.symbol for spec in SPECS]
    assert symbols[0] == "IBOV"
    assert symbols[1 : 1 + len(EQUITY_TICKERS)] == list(EQUITY_TICKERS)
    assert symbols[-3:] == ["BTC", "ETH", "SOL"]


def test_route_requires_auth():
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(router, prefix="/api/market-data")
    assert TestClient(app).get("/api/market-data/tape").status_code == 401


def test_empty_providers_do_not_invent_prices(client):
    response = client.get("/api/market-data/tape")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["eligible_for_live_trading"] is False
    assert len(body["items"]) == len(SPECS)
    assert {item["status"] for item in body["items"]} == {"indisponivel"}
    assert all(item["price"] is None for item in body["items"])
    banned = {"recommendation", "rating", "target_price", "action", "buy", "sell", "nota"}
    assert not banned.intersection(key.lower() for key in _keys(body))


def test_live_rows_use_brapi_binance_and_yahoo_for_the_index(client, monkeypatch):
    yahoo_calls: list[str] = []
    _live(
        monkeypatch,
        brapi=_brapi_book(),
        binance=_binance_book(),
        yahoo={"^BVSP": {"price": 176573, "change_pct": -0.13}},
        yahoo_calls=yahoo_calls,
    )
    body = client.get("/api/market-data/tape").json()
    by_symbol = {item["symbol"]: item for item in body["items"]}
    assert by_symbol["IBOV"]["status"] == "atual"
    assert by_symbol["IBOV"]["source"] == "yfinance"
    assert by_symbol["IBOV"]["price"] == 176573
    assert by_symbol["IBOV"]["change_pct"] == -0.13
    assert by_symbol["IBOV"]["currency"] == "PTS"
    assert by_symbol["IBOV"]["asset_id"] is None
    assert by_symbol["PETR4"]["source"] == "brapi"
    assert by_symbol["PETR4"]["asset_id"] == "PETR4"
    assert by_symbol["PETR4"]["price"] == 10
    assert by_symbol["PETR4"]["change_pct"] == 2.25
    assert by_symbol["ABEV3"]["asset_id"] is None
    assert by_symbol["BTC"]["source"] == "binance"
    assert by_symbol["BTC"]["currency"] == "USD"
    assert by_symbol["BTC"]["price"] == 85000.5
    assert by_symbol["SOL"]["change_pct"] == 3.5
    assert yahoo_calls == ["^BVSP"]
    assert body["eligible_for_live_trading"] is False


def test_yahoo_fills_a_name_brapi_missed_and_zero_price_is_not_a_quote(client, monkeypatch):
    book = _brapi_book()
    book["PETR4"] = {"price": 0, "change_pct": 9}
    _live(
        monkeypatch,
        brapi=book,
        binance=_binance_book(),
        yahoo={"PETR4.SA": {"price": 42.14, "change_pct": -2.43}, "^BVSP": {"price": 1000, "change_pct": 0.1}},
    )
    body = client.get("/api/market-data/tape").json()
    petr = next(item for item in body["items"] if item["symbol"] == "PETR4")
    vale = next(item for item in body["items"] if item["symbol"] == "VALE3")
    assert petr["source"] == "yfinance"
    assert petr["price"] == 42.14
    assert petr["change_pct"] == -2.43
    assert petr["status"] == "atual"
    assert vale["source"] == "brapi"


def test_provider_errors_keep_the_other_rows(client, monkeypatch):
    def boom(_tickers):
        raise RuntimeError("brapi down")

    async def boom_binance(_symbols):
        raise RuntimeError("binance down")

    monkeypatch.setattr(market_tape, "fetch_brapi", boom)
    monkeypatch.setattr(market_tape, "fetch_binance", boom_binance)
    monkeypatch.setattr(market_tape, "fetch_yahoo", lambda symbol: {"price": 170000, "change_pct": -0.2} if symbol == "^BVSP" else None)
    body = client.get("/api/market-data/tape").json()
    by_symbol = {item["symbol"]: item for item in body["items"]}
    assert by_symbol["IBOV"]["status"] == "atual"
    assert by_symbol["PETR4"]["status"] == "indisponivel"
    assert by_symbol["BTC"]["status"] == "indisponivel"
    assert body["eligible_for_live_trading"] is False


def test_last_known_is_marked_atrasado_with_the_original_timestamp(client, monkeypatch):
    _live(
        monkeypatch,
        brapi=_brapi_book(),
        binance=_binance_book(),
        yahoo={"^BVSP": {"price": 1000, "change_pct": 0.2}},
    )
    first = client.get("/api/market-data/tape").json()
    petr_as_of = next(item["as_of"] for item in first["items"] if item["symbol"] == "PETR4")
    Cache.delete(SNAPSHOT_KEY)
    monkeypatch.setattr(market_tape, "fetch_brapi", lambda tickers: {})
    async def _no_binance(symbols):
        return {}
    monkeypatch.setattr(market_tape, "fetch_binance", _no_binance)
    monkeypatch.setattr(market_tape, "fetch_yahoo", lambda symbol: None)
    second = client.get("/api/market-data/tape").json()
    petr = next(item for item in second["items"] if item["symbol"] == "PETR4")
    assert petr["status"] == "atrasado"
    assert petr["price"] == 10
    assert petr["source"] == "brapi"
    assert petr["as_of"] == petr_as_of
    assert second["eligible_for_live_trading"] is False


def test_snapshot_cache_skips_a_second_provider_round(client, monkeypatch):
    calls = {"n": 0}

    def brapi(tickers):
        calls["n"] += 1
        return _brapi_book()

    _live(monkeypatch, binance=_binance_book(), yahoo={"^BVSP": {"price": 1, "change_pct": 0}})
    monkeypatch.setattr(market_tape, "fetch_brapi", brapi)
    assert client.get("/api/market-data/tape").status_code == 200
    assert client.get("/api/market-data/tape").status_code == 200
    assert calls["n"] == 1


def test_non_finite_quote_is_ignored(client, monkeypatch):
    _live(
        monkeypatch,
        brapi={"PETR4": {"price": float("nan"), "change_pct": 1}},
        yahoo={"PETR4.SA": {"price": float("inf"), "change_pct": 1}},
    )
    body = client.get("/api/market-data/tape").json()
    petr = next(item for item in body["items"] if item["symbol"] == "PETR4")
    assert petr["status"] == "indisponivel"
    assert petr["price"] is None


@pytest.mark.asyncio
async def test_assemble_timeout_serves_last_known(monkeypatch):
    Cache.set(
        LAST_KEY,
        {"BTC": {"price": 100, "change_pct": -2, "source": "binance", "as_of": "2026-11-28T15:00:00+00:00"}},
        ex=3600,
    )

    async def hang(_moment):
        import asyncio
        await asyncio.sleep(5)
        return {}

    monkeypatch.setattr(market_tape, "_assemble", hang)
    monkeypatch.setattr(market_tape, "ASSEMBLE_TIMEOUT_S", 0.05)
    payload = await load_tape(now=datetime(2026, 11, 29, tzinfo=UTC))
    btc = next(item for item in payload["items"] if item["symbol"] == "BTC")
    assert btc["status"] == "atrasado"
    assert btc["price"] == 100
    assert btc["as_of"] == "2026-11-28T15:00:00+00:00"
    assert payload["eligible_for_live_trading"] is False
