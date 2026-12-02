"""Hyperliquid broker link. Testnet-first; mainnet writes stay blocked unless
armed via env AND an explicit live=True call argument. Never logs keys."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from app.core.client_mode import is_operator_role
from app.core.limiter import limiter
from app.core.security import get_current_user
from app.db.database import get_user_by_username
from app.models.derivatives_planner import StrictModel
from app.services import hyperliquid_trading as hl


async def require_operator(owner: str = Depends(get_current_user)) -> str:
    user = await get_user_by_username(owner)
    if not user or not is_operator_role(user.get("role")):
        raise HTTPException(403, "Apenas operadores autorizados podem acessar o conector Hyperliquid.")
    return owner


router = APIRouter(dependencies=[Depends(require_operator)])


class OrderRequest(StrictModel):
    coin: str = Field(min_length=1, max_length=12)
    side: str = Field(pattern="^(buy|sell)$")
    size: float = Field(gt=0)
    price: float | None = Field(default=None, gt=0)
    reduce_only: bool = False
    live: bool = False


class CancelRequest(StrictModel):
    coin: str = Field(min_length=1, max_length=12)
    oid: int = Field(ge=0)


def _cfg_or_503():
    cfg = hl.load_config()
    if hl._SDK_MISSING is not None:
        raise HTTPException(503, f"SDK Hyperliquid ausente: {hl._SDK_MISSING}")
    return cfg


@router.get("/status")
@limiter.limit("30/minute")
async def status(request: Request):
    return hl.status_payload(hl.load_config())


@router.get("/markets")
@limiter.limit("30/minute")
async def markets(request: Request):
    cfg = _cfg_or_503()
    what_broke = list(cfg.what_broke)
    try:
        def _read():
            client = hl.info_client(cfg)
            return client.all_mids(), hl.meta_map(client)

        mids, meta = await asyncio.to_thread(_read)
    except Exception as exc:
        raise HTTPException(502, f"Falha ao ler /info: {exc}") from exc
    return {"network": cfg.network, "mids": mids, "meta": meta, "what_broke": what_broke}


@router.get("/account")
@limiter.limit("30/minute")
async def account(request: Request):
    cfg = _cfg_or_503()
    if not cfg.account_address:
        raise HTTPException(422, "HYPERLIQUID_ACCOUNT_ADDRESS ausente.")
    what_broke = list(cfg.what_broke)
    try:
        def _read():
            client = hl.info_client(cfg)
            return client.user_state(cfg.account_address), client.open_orders(cfg.account_address)

        state, orders = await asyncio.to_thread(_read)
    except Exception as exc:
        raise HTTPException(502, f"Falha ao ler conta: {exc}") from exc
    return {"network": cfg.network, "state": state, "open_orders": orders, "what_broke": what_broke}


@router.post("/order")
@limiter.limit("10/minute")
async def place_order(request: Request, req: OrderRequest):
    cfg = _cfg_or_503()
    coin = req.coin.strip().upper()
    try:
        def _read():
            client = hl.info_client(cfg)
            return client.all_mids(), hl.meta_map(client)

        mids, meta = await asyncio.to_thread(_read)
    except Exception as exc:
        raise HTTPException(502, f"Falha ao ler /info: {exc}") from exc
    spec = meta.get(coin)
    if spec is None:
        raise HTTPException(422, f"Ativo desconhecido: {coin}.")
    ref_px = float(mids.get(coin, 0) or 0)
    px = req.price if req.price is not None else ref_px
    if px <= 0:
        raise HTTPException(422, f"Sem preço de referência para {coin}; informe price.")
    size = hl.round_to_lot(req.size, spec["sz_decimals"])
    if size <= 0:
        raise HTTPException(422, "Tamanho zerou após arredondar no lote mínimo.")
    notional = size * px
    blockers = hl.guard_write(cfg, live=req.live, notional_usd=notional)
    if blockers:
        raise HTTPException(403, {"detail": "Ordem bloqueada.", "blockers": blockers})
    try:
        def _send():
            ex = hl.exchange_client(cfg)
            if req.price is None:
                return ex.market_open(coin, req.side == "buy", size)
            from hyperliquid.utils.signing import OrderType

            return ex.order(
                coin, req.side == "buy", size, px, OrderType({"limit": {"tif": "Gtc"}}),
                reduce_only=req.reduce_only,
            )

        resp = await asyncio.to_thread(_send)
    except Exception as exc:
        raise HTTPException(502, f"Falha ao enviar ordem: {exc}") from exc
    return {
        "network": cfg.network,
        "coin": coin,
        "side": req.side,
        "size": size,
        "price": px,
        "notional_usd": notional,
        "reduce_only": req.reduce_only,
        "response": resp,
        "what_broke": list(cfg.what_broke),
    }


@router.post("/cancel")
@limiter.limit("10/minute")
async def cancel_order(request: Request, req: CancelRequest):
    cfg = _cfg_or_503()
    if not cfg.testnet and not cfg.live_trading:
        raise HTTPException(403, {"detail": "Cancelamento bloqueado.", "blockers": list(cfg.what_broke)})
    try:
        ex = await asyncio.to_thread(hl.exchange_client, cfg)
    except Exception as exc:
        raise HTTPException(422, f"Cliente de escrita indisponível: {exc}") from exc
    try:
        resp = await asyncio.to_thread(ex.cancel, req.coin.strip().upper(), req.oid)
    except Exception as exc:
        raise HTTPException(502, f"Falha ao cancelar: {exc}") from exc
    return {"network": cfg.network, "response": resp, "what_broke": list(cfg.what_broke)}
