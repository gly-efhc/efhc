# backend/app/routes/nft_routes.py
# =====================================================================
# Read-only эндпоинты NFT/VIP: проверка наличия NFT у кошелька.
# Никакой выдачи/доставки NFT здесь нет.
# =====================================================================

from __future__ import annotations

from typing import Annotated

from app.core.config_core import get_settings
from app.deps import get_db
from app.identity.nonfinancial_owner import NonFinancialReadOwner
from app.identity.nonfinancial_read_dependency import (
    get_nonfinancial_read_owner,
)
from app.lib.ton_address import TonAddressError, parse_ton_address
from app.services.vip_positive_periods_service import (
    wallet_in_current_vip_registry,
)
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

settings = get_settings()
router = APIRouter(prefix="/nft", tags=["nft"])


@router.get("/has_vip")
async def has_vip_nft(
    wallet: Annotated[str, Query(description="TON wallet address")],
    _owner: Annotated[
        NonFinancialReadOwner, Depends(get_nonfinancial_read_owner)
    ],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    collection = settings.TON_NFT_COLLECTION
    try:
        canonical = parse_ton_address(wallet).raw
    except TonAddressError as err:
        raise HTTPException(
            status_code=400,
            detail="Invalid TON wallet address",
        ) from err
    if not collection:
        raise HTTPException(
            status_code=500,
            detail="TON_NFT_COLLECTION not configured",
        )
    ok = await wallet_in_current_vip_registry(
        db, wallet_address=canonical
    )
    return {
        "wallet": wallet,
        "collection": collection,
        "has_vip": bool(ok),
        "has_nft": bool(ok),
    }
