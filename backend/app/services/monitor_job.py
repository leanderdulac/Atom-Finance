"""Background thesis-monitor evaluator.

Periodically evaluates open ('watching', 'active') operation_monitors against
the oracle and triggers transition notifications via monitor_alerts.
Disabled when ATOM_ENV=test or ATOM_MONITOR_JOB!=1.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app.models.monitor import TERMINAL, evaluate
from app.services import oracle
from app.services.market_sources import SourceError
from app.services.monitor_alerts import deliver_transition_channels, prepare_transition_notification

logger = logging.getLogger(__name__)


def job_enabled() -> bool:
    if os.getenv("ATOM_ENV") == "test":
        return False
    return os.getenv("ATOM_MONITOR_JOB", "0").strip() == "1"


def interval_seconds() -> int:
    raw = os.getenv("ATOM_MONITOR_JOB_SECONDS", "300").strip()
    try:
        return max(60, int(raw))
    except ValueError:
        return 300


def _row_to_monitor(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "direction": row["direction"],
        "entry": float(row["entry"]),
        "stop": float(row["stop"]),
        "target": float(row["target"]),
        "declared_at": row["declared_at"].isoformat()
        if hasattr(row["declared_at"], "isoformat") else str(row["declared_at"]),
        "horizon_days": int(row["horizon_days"]),
        "state": row["state"],
        "last_spot": row.get("last_spot"),
        "entered_at": row["entered_at"].isoformat()
        if row.get("entered_at") and hasattr(row["entered_at"], "isoformat")
        else row.get("entered_at"),
        "entry_px": row.get("entry_px"),
    }


def _as_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


async def check_open_monitors(
    *,
    pool: Any | None = None,
    spot_fn: Any | None = None,
    limit: int = 50,
) -> dict[str, int]:
    """Evaluate up to `limit` non-terminal monitors once and dispatch alerts."""
    if pool is None:
        from app.db.postgres import get_pool
        active_pool: Any = await get_pool()
    else:
        active_pool = pool
    fetch_spot = spot_fn or oracle.spot

    async with active_pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT id, owner, ticker FROM operation_monitors "
            "WHERE state IN ('watching', 'active') "
            "ORDER BY last_check ASC NULLS FIRST LIMIT $1",
            limit,
        )

    checked = 0
    transitioned = 0
    notified = 0
    skipped = 0

    for item in rows:
        monitor_id = str(item["id"])
        owner = str(item["owner"])
        ticker = str(item["ticker"])
        try:
            quote = await fetch_spot(ticker, owner)
        except SourceError:
            skipped += 1
            continue
        except Exception as exc:
            logger.warning("Monitor job oracle error for %s (%s)", ticker, type(exc).__name__)
            skipped += 1
            continue

        if not quote or not quote.get("usable") or quote.get("price") is None:
            skipped += 1
            continue

        pending: dict[str, Any] | None = None
        async with active_pool.acquire() as conn, conn.transaction():
            from app.api.paper_trades import lock_owner
            await lock_owner(conn, owner)
            row = await conn.fetchrow(
                "SELECT * FROM operation_monitors WHERE id=$1 AND owner=$2 FOR UPDATE",
                monitor_id, owner,
            )
            if not row or row["state"] in TERMINAL:
                skipped += 1
                continue

            now = datetime.now(UTC)
            spot = float(quote["price"])
            try:
                result = evaluate(
                    _row_to_monitor(dict(row)),
                    spot,
                    now.isoformat(),
                    {
                        "usable": bool(quote["usable"]),
                        "stale": bool(quote.get("stale")),
                        "disagreement_bps": quote.get("disagreement_bps"),
                    },
                )
            except ValueError as exc:
                logger.warning("Monitor job evaluate error for %s: %s", monitor_id, exc)
                skipped += 1
                continue

            await conn.execute(
                "UPDATE operation_monitors SET state=$1, last_spot=$2, last_check=$3,"
                " entered_at=$4, entry_px=$5 WHERE id=$6 AND owner=$7",
                result["state"], spot, now,
                _as_dt(result["entered_at"]), result["entry_px"], monitor_id, owner,
            )
            await conn.execute(
                "INSERT INTO monitor_checks (id, monitor_id, owner, checked_at, spot,"
                " oracle_usable, disagreement_bps, state, alerts, metrics)"
                " VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
                str(uuid4()), monitor_id, owner, now, spot,
                bool(quote["usable"]), quote.get("disagreement_bps"), result["state"],
                result["alerts"], result["metrics"],
            )
            checked += 1
            if result["state"] != result["prev_state"]:
                transitioned += 1
                pending = await prepare_transition_notification(
                    conn,
                    monitor_id=monitor_id,
                    owner=owner,
                    ticker=ticker,
                    result=result,
                    now=now,
                )

        if pending:
            await deliver_transition_channels(active_pool, pending)
            notified += 1

    return {"checked": checked, "transitioned": transitioned, "notified": notified, "skipped": skipped}


async def loop() -> None:
    delay = interval_seconds()
    logger.info("Monitor check job armed every %ss", delay)
    while True:
        await asyncio.sleep(delay)
        try:
            summary = await check_open_monitors()
            if summary["transitioned"] or summary["checked"]:
                logger.info("Monitor job tick: %s", summary)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Monitor job tick failed")
