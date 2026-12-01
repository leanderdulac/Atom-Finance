"""Active monitor alerts: delivery channels, webhook validation, background job, and API."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.limiter import limiter
from app.core.security import create_access_token, hash_password
from app.db import database
from app.db.postgres import get_pool
from app.services import monitor_alerts, monitor_job, oracle


def test_validate_webhook_url_rules():
    assert monitor_alerts.validate_webhook_url("") == ""
    assert monitor_alerts.validate_webhook_url("https://alerts.acme.test/hook") == "https://alerts.acme.test/hook"
    for bad in (
        "http://alerts.acme.test/hook",
        "https://localhost/hook",
        "https://127.0.0.1/hook",
        "https://10.0.0.5/hook",
        "https://169.254.169.254/latest",
        "https://db.internal/hook",
    ):
        with pytest.raises(ValueError):
            monitor_alerts.validate_webhook_url(bad)


def test_send_email_sync_paths(monkeypatch):
    monkeypatch.delenv("ATOM_SMTP_HOST", raising=False)
    monkeypatch.delenv("ATOM_SMTP_FROM", raising=False)
    assert monitor_alerts.send_email_sync("a@b.com", "sub", "body")["status"] == "skipped"

    monkeypatch.setenv("ATOM_SMTP_HOST", "smtp.acme.test")
    monkeypatch.setenv("ATOM_SMTP_FROM", "atom@acme.test")
    monkeypatch.setenv("ATOM_SMTP_PORT", "587")
    monkeypatch.setenv("ATOM_SMTP_USER", "atom")
    monkeypatch.setenv("ATOM_SMTP_PASSWORD", "pw")

    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=10):
            self.host, self.port = host, port

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self):
            sent.append("starttls")

        def login(self, u, p):
            sent.append(("login", u))

        def send_message(self, msg):
            sent.append(("msg", msg["To"], msg["Subject"]))

    monkeypatch.setattr(monitor_alerts.smtplib, "SMTP", FakeSMTP)
    res = monitor_alerts.send_email_sync("alice@acme.test", "[ATOM] PETR4", "Ativa")
    assert res == {"channel": "email", "status": "delivered"}
    assert ("msg", "alice@acme.test", "[ATOM] PETR4") in sent


def test_send_webhook_sync_paths(monkeypatch):
    monkeypatch.setattr(
        monitor_alerts.httpx,
        "post",
        lambda url, json, timeout, follow_redirects: SimpleNamespace(status_code=204),
    )
    assert monitor_alerts.send_webhook_sync("https://hooks.acme.test/1", {"x": 1}) == {
        "channel": "webhook",
        "status": "delivered",
    }
    monkeypatch.setattr(
        monitor_alerts.httpx,
        "post",
        lambda url, json, timeout, follow_redirects: SimpleNamespace(status_code=500),
    )
    assert monitor_alerts.send_webhook_sync("https://hooks.acme.test/1", {"x": 1}) == {
        "channel": "webhook",
        "status": "failed",
        "reason": "http_500",
    }


@pytest.mark.asyncio
async def test_monitor_job_and_notifications_lifecycle(monkeypatch):
    await database.create_user("alice", "alice@acme.test", hash_password("a-secure-test-password"), role="analyst")
    await database.create_user("bob", "bob@acme.test", hash_password("a-secure-test-password"), role="analyst")

    pool = await get_pool()
    now = datetime.now(UTC)
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO operation_monitors "
            "(id, owner, ticker, direction, entry, stop, target, horizon_days, size, vol_annual, state, declared_at) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)",
            "m-alice", "alice", "PETR4", "long", 38.0, 36.0, 41.0, 21, 10.0, 0.3,
            "watching", now - timedelta(days=1),
        )
        await conn.execute(
            "INSERT INTO operation_monitors "
            "(id, owner, ticker, direction, entry, stop, target, horizon_days, size, vol_annual, state, declared_at) "
            "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)",
            "m-done", "alice", "VALE3", "long", 60.0, 57.0, 65.0, 21, 10.0, 0.3,
            "stopped", now - timedelta(days=2),
        )

    sent_emails = []
    monkeypatch.setenv("ATOM_SMTP_HOST", "smtp.acme.test")
    monkeypatch.setenv("ATOM_SMTP_FROM", "atom@acme.test")
    monkeypatch.setattr(
        monitor_alerts,
        "send_email_sync",
        lambda to_email, subject, body: sent_emails.append((to_email, subject)) or {"channel": "email", "status": "delivered"},
    )

    async def _spot(ticker, owner=""):
        return {
            "usable": True,
            "price": 38.05,  # triggers watching -> active (within 0.5% first sight)
            "stale": [],
            "disagreement_bps": 0.0,
            "blockers": [],
        }

    summary = await monitor_job.check_open_monitors(pool=pool, spot_fn=_spot)
    assert summary == {"checked": 1, "transitioned": 1, "notified": 1, "skipped": 0}
    assert sent_emails == [("alice@acme.test", "[ATOM] PETR4: Ativa")]

    # Second tick without transition: still checked, no extra notification.
    summary2 = await monitor_job.check_open_monitors(pool=pool, spot_fn=_spot)
    assert summary2 == {"checked": 1, "transitioned": 0, "notified": 0, "skipped": 0}

    # Verify API endpoints: notifications list, scoping, mark read, alert prefs.
    from main import app
    limiter.reset()
    client = TestClient(app)
    alice_hdr = {"Authorization": f"Bearer {create_access_token('alice')}"}
    bob_hdr = {"Authorization": f"Bearer {create_access_token('bob')}"}

    notifs = client.get("/api/client/monitors/notifications", headers=alice_hdr)
    assert notifs.status_code == 200, notifs.text
    body = notifs.json()
    assert body["unread_count"] == 1
    assert body["smtp_configured"] is True
    n = body["notifications"][0]
    assert n["ticker"] == "PETR4"
    assert n["prev_state"] == "watching"
    assert n["new_state"] == "active"
    assert any(c["channel"] == "email" and c["status"] == "delivered" for c in n["channels"])

    # Bob cannot see or mark Alice's notification.
    assert client.get("/api/client/monitors/notifications", headers=bob_hdr).json()["unread_count"] == 0
    assert client.post(f"/api/client/monitors/notifications/{n['id']}/read", headers=bob_hdr).status_code == 404

    # Alice marks read.
    read_res = client.post(f"/api/client/monitors/notifications/{n['id']}/read", headers=alice_hdr)
    assert read_res.status_code == 200
    assert client.get("/api/client/monitors/notifications", headers=alice_hdr).json()["unread_count"] == 0

    # Alert prefs validation & persistence.
    bad_pref = client.put(
        "/api/client/monitors/alert-prefs",
        headers=alice_hdr,
        json={"email_enabled": True, "webhook_url": "http://127.0.0.1/bad", "notify_on_state_change": True},
    )
    assert bad_pref.status_code == 400
    good_pref = client.put(
        "/api/client/monitors/alert-prefs",
        headers=alice_hdr,
        json={"email_enabled": False, "webhook_url": "https://hooks.acme.test/atom", "notify_on_state_change": True},
    )
    assert good_pref.status_code == 200
    got_pref = client.get("/api/client/monitors/alert-prefs", headers=alice_hdr).json()
    assert got_pref["email_enabled"] is False
    assert got_pref["webhook_url"] == "https://hooks.acme.test/atom"
    assert got_pref["account_email"] == "alice@acme.test"

    # Manual check triggering active -> target_hit creates another notification and calls webhook.
    webhooks = []
    monkeypatch.setattr(
        monitor_alerts,
        "send_webhook_sync",
        lambda url, payload: webhooks.append((url, payload["new_state"])) or {"channel": "webhook", "status": "delivered"},
    )

    async def _hit_spot(ticker, owner=""):
        return {"usable": True, "price": 41.2, "stale": [], "disagreement_bps": 0.0, "blockers": []}

    monkeypatch.setattr(oracle, "spot", _hit_spot)
    chk = client.post("/api/client/monitors/m-alice/check", headers=alice_hdr)
    assert chk.status_code == 200
    chk_body = chk.json()
    assert chk_body["state"] == "target_hit"
    assert chk_body["notification"]["new_state"] == "target_hit"
    assert webhooks == [("https://hooks.acme.test/atom", "target_hit")]

    read_all = client.post("/api/client/monitors/notifications/read-all", headers=alice_hdr)
    assert read_all.status_code == 200
    assert client.get("/api/client/monitors/notifications", headers=alice_hdr).json()["unread_count"] == 0
