"""Hyperliquid broker link — guards, config and endpoints. No network."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.hyperliquid import require_operator, router
from app.core.security import create_access_token, get_current_user, hash_password
from app.db import database
from app.services import hyperliquid_trading as hl


def _env(monkeypatch, **pairs):
    for key in (
        "HYPERLIQUID_TESTNET",
        "HYPERLIQUID_API_WALLET_KEY",
        "HYPERLIQUID_ACCOUNT_ADDRESS",
        "HYPERLIQUID_LIVE_TRADING",
        "HYPERLIQUID_MAX_NOTIONAL_USD",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in pairs.items():
        monkeypatch.setenv(key, value)


def _client(monkeypatch):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: "alice"
    app.dependency_overrides[require_operator] = lambda: "alice"
    return TestClient(app, raise_server_exceptions=False)


class _FakeInfo:
    def __init__(self, *args, **kwargs):
        pass

    def all_mids(self):
        return {"BTC": "67000.5", "ETH": "3500.0"}

    def meta(self):
        return {
            "universe": [
                {"name": "BTC", "szDecimals": 5, "maxLeverage": 50},
                {"name": "ETH", "szDecimals": 4, "maxLeverage": 50},
            ]
        }

    def user_state(self, address):
        return {"address": address, "marginSummary": {"accountValue": "1000.0"}}

    def open_orders(self, address):
        return []


class _FakeExchange:
    def __init__(self):
        self.calls = []

    def market_open(self, name, is_buy, sz, **kwargs):
        self.calls.append(("market_open", name, is_buy, sz))
        return {"status": "ok"}

    def order(self, name, is_buy, sz, px, order_type, **kwargs):
        self.calls.append(("order", name, is_buy, sz, px))
        return {"status": "ok"}

    def cancel(self, name, oid):
        self.calls.append(("cancel", name, oid))
        return {"status": "ok"}


# --- config & guards ---


def test_defaults_are_testnet_blocked(monkeypatch):
    _env(monkeypatch)
    cfg = hl.load_config()
    assert cfg.testnet is True
    assert cfg.live_trading is False
    assert cfg.base_url == "https://api.hyperliquid-testnet.xyz"
    assert cfg.max_notional_usd == 100.0


def test_write_needs_keys(monkeypatch):
    _env(monkeypatch)
    cfg = hl.load_config()
    blockers = hl.guard_write(cfg, live=False, notional_usd=10)
    assert any("HYPERLIQUID_API_WALLET_KEY" in b for b in blockers)
    assert any("HYPERLIQUID_ACCOUNT_ADDRESS" in b for b in blockers)


def test_testnet_write_allowed_with_keys_under_cap(monkeypatch):
    _env(
        monkeypatch,
        HYPERLIQUID_API_WALLET_KEY="0xabc",
        HYPERLIQUID_ACCOUNT_ADDRESS="0xmaster",
    )
    cfg = hl.load_config()
    assert hl.guard_write(cfg, live=False, notional_usd=10) == []


def test_notional_cap_blocks(monkeypatch):
    _env(
        monkeypatch,
        HYPERLIQUID_API_WALLET_KEY="0xabc",
        HYPERLIQUID_ACCOUNT_ADDRESS="0xmaster",
        HYPERLIQUID_MAX_NOTIONAL_USD="50",
    )
    cfg = hl.load_config()
    blockers = hl.guard_write(cfg, live=False, notional_usd=51)
    assert any("teto" in b for b in blockers)


def test_mainnet_blocked_by_default(monkeypatch):
    _env(
        monkeypatch,
        HYPERLIQUID_TESTNET="false",
        HYPERLIQUID_API_WALLET_KEY="0xabc",
        HYPERLIQUID_ACCOUNT_ADDRESS="0xmaster",
    )
    cfg = hl.load_config()
    assert cfg.network == "mainnet"
    blockers = hl.guard_write(cfg, live=True, notional_usd=10)
    assert any("LIVE_TRADING" in b for b in blockers)


def test_mainnet_needs_flag_and_explicit_live(monkeypatch):
    _env(
        monkeypatch,
        HYPERLIQUID_TESTNET="false",
        HYPERLIQUID_LIVE_TRADING="true",
        HYPERLIQUID_API_WALLET_KEY="0xabc",
        HYPERLIQUID_ACCOUNT_ADDRESS="0xmaster",
    )
    cfg = hl.load_config()
    assert any("live=True" in b for b in hl.guard_write(cfg, live=False, notional_usd=10))
    assert hl.guard_write(cfg, live=True, notional_usd=10) == []


def test_round_to_lot():
    assert hl.round_to_lot(0.123456, 3) == 0.123
    assert hl.round_to_lot(-1, 3) == 0.0


def test_status_never_leaks_key(monkeypatch):
    _env(monkeypatch, HYPERLIQUID_API_WALLET_KEY="super-secret-key")
    payload = hl.status_payload(hl.load_config())
    assert "super-secret-key" not in str(payload)
    assert payload["wallet_configured"] is True


# --- endpoints (mocked SDK, no network) ---


def test_status_endpoint(monkeypatch):
    _env(monkeypatch)
    resp = _client(monkeypatch).get("/status")
    assert resp.status_code == 200
    assert resp.json()["network"] == "testnet"


def test_markets_endpoint(monkeypatch):
    _env(monkeypatch)
    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    resp = _client(monkeypatch).get("/markets")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mids"]["BTC"] == "67000.5"
    assert body["meta"]["BTC"]["sz_decimals"] == 5


def test_order_blocked_without_keys(monkeypatch):
    _env(monkeypatch)
    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    resp = _client(monkeypatch).post(
        "/order", json={"coin": "BTC", "side": "buy", "size": 0.001}
    )
    assert resp.status_code == 403
    assert "blockers" in resp.json()["detail"] or "blockers" in str(resp.json())


def test_order_unknown_coin(monkeypatch):
    _env(
        monkeypatch,
        HYPERLIQUID_API_WALLET_KEY="0xabc",
        HYPERLIQUID_ACCOUNT_ADDRESS="0xmaster",
    )
    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    resp = _client(monkeypatch).post(
        "/order", json={"coin": "NOPE", "side": "buy", "size": 1}
    )
    assert resp.status_code == 422


def test_order_testnet_market_sends(monkeypatch):
    _env(
        monkeypatch,
        HYPERLIQUID_API_WALLET_KEY="0xabc",
        HYPERLIQUID_ACCOUNT_ADDRESS="0xmaster",
    )
    fake = _FakeExchange()
    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    monkeypatch.setattr(hl, "exchange_client", lambda cfg: fake)
    resp = _client(monkeypatch).post(
        "/order", json={"coin": "BTC", "side": "buy", "size": 0.001}
    )
    assert resp.status_code == 200
    assert fake.calls and fake.calls[0][0] == "market_open"
    assert resp.json()["network"] == "testnet"


def test_order_over_cap_blocked(monkeypatch):
    _env(
        monkeypatch,
        HYPERLIQUID_API_WALLET_KEY="0xabc",
        HYPERLIQUID_ACCOUNT_ADDRESS="0xmaster",
    )
    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    resp = _client(monkeypatch).post(
        "/order", json={"coin": "BTC", "side": "buy", "size": 1.0}
    )
    assert resp.status_code == 403


def test_cancel_testnet(monkeypatch):
    _env(
        monkeypatch,
        HYPERLIQUID_API_WALLET_KEY="0xabc",
        HYPERLIQUID_ACCOUNT_ADDRESS="0xmaster",
    )
    fake = _FakeExchange()
    monkeypatch.setattr(hl, "exchange_client", lambda cfg: fake)
    resp = _client(monkeypatch).post("/cancel", json={"coin": "BTC", "oid": 123})
    assert resp.status_code == 200
    assert fake.calls == [("cancel", "BTC", 123)]


# --- safety and failure paths ---

_KEYS = {"HYPERLIQUID_API_WALLET_KEY": "0xabc", "HYPERLIQUID_ACCOUNT_ADDRESS": "0xmaster"}


def test_mainnet_order_blocked_without_touching_exchange(monkeypatch):
    _env(monkeypatch, HYPERLIQUID_TESTNET="false", **_KEYS)
    fake = _FakeExchange()
    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    monkeypatch.setattr(hl, "exchange_client", lambda cfg: fake)
    resp = _client(monkeypatch).post(
        "/order", json={"coin": "BTC", "side": "buy", "size": 0.001, "live": True}
    )
    assert resp.status_code == 403
    assert fake.calls == []


def test_mainnet_cancel_blocked_unless_armed(monkeypatch):
    _env(monkeypatch, HYPERLIQUID_TESTNET="false", **_KEYS)
    fake = _FakeExchange()
    monkeypatch.setattr(hl, "exchange_client", lambda cfg: fake)
    resp = _client(monkeypatch).post("/cancel", json={"coin": "BTC", "oid": 1})
    assert resp.status_code == 403
    assert fake.calls == []


def test_order_limit_uses_given_price(monkeypatch):
    _env(monkeypatch, **_KEYS)
    fake = _FakeExchange()
    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    monkeypatch.setattr(hl, "exchange_client", lambda cfg: fake)
    resp = _client(monkeypatch).post(
        "/order",
        json={"coin": "eth", "side": "sell", "size": 0.01, "price": 3400, "reduce_only": True},
    )
    assert resp.status_code == 200, resp.text
    assert fake.calls == [("order", "ETH", False, 0.01, 3400)]
    assert resp.json()["reduce_only"] is True


def test_order_size_rounding_to_zero_rejected(monkeypatch):
    _env(monkeypatch, **_KEYS)
    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    resp = _client(monkeypatch).post(
        "/order", json={"coin": "BTC", "side": "buy", "size": 0.000001}
    )
    assert resp.status_code == 422


def test_order_without_reference_price_rejected(monkeypatch):
    _env(monkeypatch, **_KEYS)

    class NoMids(_FakeInfo):
        def all_mids(self):
            return {}

    monkeypatch.setattr(hl, "info_client", lambda cfg: NoMids())
    resp = _client(monkeypatch).post(
        "/order", json={"coin": "BTC", "side": "buy", "size": 0.001}
    )
    assert resp.status_code == 422


def test_order_info_and_exchange_failures_are_502(monkeypatch):
    _env(monkeypatch, **_KEYS)
    body = {"coin": "BTC", "side": "buy", "size": 0.001}

    class Boom(_FakeInfo):
        def all_mids(self):
            raise RuntimeError("down")

    monkeypatch.setattr(hl, "info_client", lambda cfg: Boom())
    assert _client(monkeypatch).post("/order", json=body).status_code == 502

    class BadExchange(_FakeExchange):
        def market_open(self, *a, **k):
            raise RuntimeError("rejected")

    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    monkeypatch.setattr(hl, "exchange_client", lambda cfg: BadExchange())
    assert _client(monkeypatch).post("/order", json=body).status_code == 502


def test_account_endpoint(monkeypatch):
    monkeypatch.setattr(hl, "info_client", lambda cfg: _FakeInfo())
    _env(monkeypatch)
    assert _client(monkeypatch).get("/account").status_code == 422
    _env(monkeypatch, **_KEYS)
    resp = _client(monkeypatch).get("/account")
    assert resp.status_code == 200
    assert resp.json()["state"]["address"] == "0xmaster"
    assert "0xabc" not in resp.text


def test_cancel_exchange_failure_is_502(monkeypatch):
    _env(monkeypatch, **_KEYS)

    class BadExchange(_FakeExchange):
        def cancel(self, name, oid):
            raise RuntimeError("nope")

    monkeypatch.setattr(hl, "exchange_client", lambda cfg: BadExchange())
    resp = _client(monkeypatch).post("/cancel", json={"coin": "BTC", "oid": 1})
    assert resp.status_code == 502


def test_mainnet_cancel_never_instantiates_exchange(monkeypatch):
    _env(monkeypatch, HYPERLIQUID_TESTNET="false", **_KEYS)
    monkeypatch.setattr(
        hl, "exchange_client",
        lambda cfg: (_ for _ in ()).throw(AssertionError("exchange_client must not be called")),
    )
    resp = _client(monkeypatch).post("/cancel", json={"coin": "BTC", "oid": 1})
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_non_operator_blocked_even_without_client_mode(monkeypatch):
    await database.create_user("ana", "ana@example.test", hash_password("a-secure-test-password"), role="analyst")
    await database.create_user("mesa", "mesa@example.test", hash_password("a-secure-test-password"), role="admin")
    monkeypatch.setenv("ATOM_CLIENT_MODE", "false")

    from main import app
    client = TestClient(app)
    ana = {"Authorization": f"Bearer {create_access_token('ana')}"}
    mesa = {"Authorization": f"Bearer {create_access_token('mesa')}"}
    assert client.get("/api/broker/hyperliquid/status", headers=ana).status_code == 403
    assert client.get("/api/broker/hyperliquid/status", headers=mesa).status_code == 200
