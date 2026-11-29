"""Quote strip. Authenticated read; client mode allowlists this path only."""
from __future__ import annotations

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request

from app.core.limiter import limiter
from app.core.security import get_current_user
from app.services.market_tape import _fallback_envelope, load_tape

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(get_current_user)])


@router.get("/tape")
@limiter.limit("30/minute")
async def market_tape(request: Request) -> dict:
    """Symbol, last price and percent change for the research universe.

    Provider failures stay inside the payload (``atrasado`` or ``indisponivel``).
    ``eligible_for_live_trading`` is always false.
    """
    try:
        return await load_tape()
    except Exception:
        logger.warning("tape route failed closed", exc_info=True)
        payload = _fallback_envelope(datetime.now(UTC))
        payload["eligible_for_live_trading"] = False
        return payload
