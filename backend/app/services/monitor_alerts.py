"""Active monitor alert formatting and delivery (in-app, SMTP email, webhook).

In-app notifications are always recorded on state transitions. External
channels (SMTP email and optional HTTPS webhook) are opt-in/env-configured
and never block or fail monitor evaluation if unavailable.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import os
import smtplib
import socket
from datetime import UTC, datetime
from email.message import EmailMessage
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

logger = logging.getLogger(__name__)

STATE_PT: dict[str, str] = {
    "watching": "Aguardando entrada",
    "active": "Ativa",
    "stopped": "Stop tocado",
    "target_hit": "Alvo tocado",
    "expired": "Vencida",
}


def smtp_configured() -> bool:
    return bool(os.getenv("ATOM_SMTP_HOST", "").strip() and os.getenv("ATOM_SMTP_FROM", "").strip())


def _truthy(val: str | None, default: bool = True) -> bool:
    if val is None or not val.strip():
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_webhook_url(raw: str) -> str:
    url = (raw or "").strip()
    if not url:
        return ""
    parts = urlsplit(url)
    if parts.scheme.lower() != "https" or not parts.hostname:
        raise ValueError("Webhook precisa ser uma URL HTTPS válida.")
    host = parts.hostname.lower().rstrip(".")
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("Host local/interno não é permitido para webhook.")
    if _is_forbidden_ip(host):
        raise ValueError("Endereço IP privado/reservado não é permitido para webhook.")
    try:
        for info in socket.getaddrinfo(host, None):
            resolved = info[4][0]
            if isinstance(resolved, str) and _is_forbidden_ip(resolved):
                raise ValueError("Host resolve para IP privado/reservado.")
    except socket.gaierror:
        # DNS may not be reachable in offline unit tests; URL syntax and literal IP checks still apply.
        pass
    return url


def build_transition_copy(ticker: str, prev_state: str, new_state: str,
                          spot: float, exit_reason: str = "") -> tuple[str, str]:
    prev_pt = STATE_PT.get(prev_state, prev_state)
    new_pt = STATE_PT.get(new_state, new_state)
    title = f"{ticker}: {new_pt}"
    detail = f"Monitor de {ticker} mudou de '{prev_pt}' para '{new_pt}' no preço {spot}."
    if exit_reason:
        detail = f"{detail} {exit_reason}"
    detail = f"{detail} (Simulação paper — nenhuma ordem enviada à corretora.)"
    return title, detail


def send_email_sync(to_email: str, subject: str, body: str) -> dict[str, str]:
    host = os.getenv("ATOM_SMTP_HOST", "").strip()
    sender = os.getenv("ATOM_SMTP_FROM", "").strip()
    if not host or not sender:
        return {"channel": "email", "status": "skipped", "reason": "smtp_not_configured"}
    if not to_email or "@" not in to_email:
        return {"channel": "email", "status": "skipped", "reason": "missing_recipient_email"}

    port_raw = os.getenv("ATOM_SMTP_PORT", "587").strip()
    try:
        port = int(port_raw)
    except ValueError:
        port = 587
    use_tls = _truthy(os.getenv("ATOM_SMTP_TLS"), default=True)
    user = os.getenv("ATOM_SMTP_USER", "").strip()
    password = os.getenv("ATOM_SMTP_PASSWORD", "")

    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    try:
        if port == 465 and use_tls:
            with smtplib.SMTP_SSL(host, port, timeout=10) as client:
                if user:
                    client.login(user, password)
                client.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=10) as client:
                if use_tls:
                    client.starttls()
                if user:
                    client.login(user, password)
                client.send_message(msg)
        return {"channel": "email", "status": "delivered"}
    except Exception as exc:
        logger.warning("SMTP alert delivery failed (%s)", type(exc).__name__)
        return {"channel": "email", "status": "failed", "reason": type(exc).__name__}


def send_webhook_sync(url: str, payload: dict[str, Any]) -> dict[str, str]:
    if not url:
        return {"channel": "webhook", "status": "skipped", "reason": "not_configured"}
    try:
        validate_webhook_url(url)
    except ValueError as exc:
        return {"channel": "webhook", "status": "skipped", "reason": str(exc)}
    try:
        resp = httpx.post(url, json=payload, timeout=5.0, follow_redirects=False)
        if 200 <= resp.status_code < 300:
            return {"channel": "webhook", "status": "delivered"}
        return {"channel": "webhook", "status": "failed", "reason": f"http_{resp.status_code}"}
    except Exception as exc:
        logger.warning("Webhook alert delivery failed (%s)", type(exc).__name__)
        return {"channel": "webhook", "status": "failed", "reason": type(exc).__name__}


async def prepare_transition_notification(
    conn: Any,
    *,
    monitor_id: str,
    owner: str,
    ticker: str,
    result: dict[str, Any],
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Persist an in-app notification inside the caller's DB transaction.

    Returns a pending dispatch descriptor so external I/O (SMTP/webhook)
    runs *after* the transaction commits and advisory locks are released.
    """
    prev_state = str(result.get("prev_state") or "")
    new_state = str(result.get("state") or "")
    if not prev_state or not new_state or prev_state == new_state:
        return None

    ts = now or datetime.now(UTC)
    spot = float(result["spot"])
    title, message = build_transition_copy(
        ticker, prev_state, new_state, spot, str(result.get("exit_reason") or "")
    )
    channels: list[dict[str, str]] = [{"channel": "in_app", "status": "delivered"}]

    pref_row = await conn.fetchrow(
        "SELECT email_enabled, webhook_url, notify_on_state_change "
        "FROM monitor_alert_prefs WHERE owner=$1",
        owner,
    )
    pref = dict(pref_row) if pref_row is not None else {}
    notify_on_change = bool(pref.get("notify_on_state_change", True))
    email_enabled = bool(pref.get("email_enabled", True))
    webhook_url = str(pref.get("webhook_url") or "")

    to_email = ""
    if notify_on_change and email_enabled:
        user_row = await conn.fetchrow("SELECT email FROM users WHERE username=$1", owner)
        user_dict = dict(user_row) if user_row is not None else {}
        to_email = str(user_dict.get("email") or "")

    notif_id = str(uuid4())
    await conn.execute(
        "INSERT INTO monitor_notifications "
        "(id, monitor_id, owner, ticker, prev_state, new_state, kind, title, message, spot, channels, created_at) "
        "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)",
        notif_id, monitor_id, owner, ticker, prev_state, new_state,
        "state_changed", title, message, spot, channels, ts,
    )
    effective_webhook = webhook_url or os.getenv("ATOM_ALERT_WEBHOOK_URL", "").strip()
    return {
        "id": notif_id,
        "monitor_id": monitor_id,
        "owner": owner,
        "ticker": ticker,
        "prev_state": prev_state,
        "new_state": new_state,
        "title": title,
        "message": message,
        "spot": spot,
        "channels": channels,
        "created_at": ts.isoformat(),
        "_notify_on_change": notify_on_change,
        "_email_enabled": email_enabled,
        "_to_email": to_email,
        "_webhook_url": effective_webhook,
    }


async def deliver_transition_channels(pool: Any, pending: dict[str, Any] | None) -> list[dict[str, str]]:
    """Best-effort external delivery after transaction commit; updates stored channels."""
    if not pending:
        return []
    channels = list(pending["channels"])
    if pending.get("_notify_on_change"):
        if pending.get("_email_enabled"):
            to_email = str(pending.get("_to_email") or "")
            if smtp_configured() and to_email:
                channels.append(
                    await asyncio.to_thread(
                        send_email_sync, to_email, f"[ATOM] {pending['title']}", pending["message"]
                    )
                )
            elif not smtp_configured():
                channels.append({"channel": "email", "status": "skipped", "reason": "smtp_not_configured"})
            else:
                channels.append({"channel": "email", "status": "skipped", "reason": "missing_recipient_email"})

        webhook_url = str(pending.get("_webhook_url") or "")
        if webhook_url:
            wh_payload = {
                "event": "monitor.state_changed",
                "monitor_id": pending["monitor_id"],
                "ticker": pending["ticker"],
                "prev_state": pending["prev_state"],
                "new_state": pending["new_state"],
                "spot": pending["spot"],
                "title": pending["title"],
                "message": pending["message"],
                "checked_at": pending["created_at"],
                "eligible_for_live_trading": False,
            }
            channels.append(await asyncio.to_thread(send_webhook_sync, webhook_url, wh_payload))

    if len(channels) > 1:
        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE monitor_notifications SET channels=$1 WHERE id=$2 AND owner=$3",
                    channels, pending["id"], pending["owner"],
                )
        except Exception as exc:
            logger.warning("Failed to record notification channel status (%s)", type(exc).__name__)
    return channels


def public_notification_view(pending: dict[str, Any], channels: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "id": pending["id"],
        "monitor_id": pending["monitor_id"],
        "ticker": pending["ticker"],
        "prev_state": pending["prev_state"],
        "new_state": pending["new_state"],
        "title": pending["title"],
        "message": pending["message"],
        "spot": pending["spot"],
        "channels": channels,
        "created_at": pending["created_at"],
    }
