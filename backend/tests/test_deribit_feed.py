"""Deribit keyless feed — offline fixtures, no network."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from app.services.deribit_feed import (
    build_surface,
    fetch_chain,
    fetch_index,
    parse_chain_summary,
    parse_instrument,
)

ROWS = [
    {"instrument_name": "BTC-25JUN27-64000-C", "mark_iv": 47.4,
     "bid_price": 0.05, "ask_price": 0.06, "open_interest": 42.7, "volume": 39.7},
    {"instrument_name": "BTC-25JUN27-64000-P", "mark_iv": 52.1,
     "bid_price": 0.04, "ask_price": 0.05, "open_interest": 10.0, "volume": 5.0},
    {"instrument_name": "GARBAGE", "mark_iv": 10.0},
    {"instrument_name": "BTC-25JUN27-64000-C", "mark_iv": -3.0},
    {"instrument_name": "BTC-25JUN27-64000-C", "mark_iv": None},
]


def test_parse_instrument():
    T, K, side = parse_instrument("BTC-25JUN27-64000-C",
                                  as_of=datetime(2026, 11, 21, tzinfo=UTC))
    assert K == 64000.0 and side == "C" and 0.5 < T < 0.7
    with pytest.raises(ValueError):
        parse_instrument("NOPE-1X-0-Z")


def test_parse_chain_summary_drops_junk():
    quotes = parse_chain_summary(ROWS)
    assert len(quotes) == 2
    assert quotes[0].mark_iv == 47.4 and quotes[0].open_interest == 42.7
    assert parse_chain_summary({"nope": 1}) == []


def test_build_surface_groups_by_expiry():
    quotes = parse_chain_summary(ROWS)
    surf = build_surface(quotes, 60000.0)
    assert surf["spot"] == 60000.0
    assert len(surf["expiries"]) == 1
    assert len(surf["expiries"][0]["points"]) == 2
    with pytest.raises(ValueError):
        build_surface(quotes, 0.0)


def _client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_fetch_chain_ok_and_bad_coin():
    async with _client(lambda r: httpx.Response(200, json={"result": ROWS})) as c:
        quotes = await fetch_chain("btc", client=c)
    assert len(quotes) == 2
    async with _client(lambda r: httpx.Response(200, json={"result": ROWS})) as c:
        with pytest.raises(ValueError):
            await fetch_chain("DOGE", client=c)


@pytest.mark.asyncio
async def test_fetch_chain_upstream_failure_is_empty():
    async with _client(lambda r: httpx.Response(500, json={})) as c:
        assert await fetch_chain("BTC", client=c) == []
    async with _client(lambda r: httpx.Response(200, json={"weird": 1})) as c:
        assert await fetch_chain("BTC", client=c) == []


@pytest.mark.asyncio
async def test_fetch_index():
    async with _client(lambda r: httpx.Response(
            200, json={"result": {"index_price": 60010.5}})) as c:
        assert await fetch_index("BTC", client=c) == 60010.5
    async with _client(lambda r: httpx.Response(500, json={})) as c:
        assert await fetch_index("BTC", client=c) is None
