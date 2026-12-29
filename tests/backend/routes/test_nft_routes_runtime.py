from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from app.domain.finance.ton_assets import EFHC_VIP_NFT_COLLECTION_ADDRESS
from app.identity.nonfinancial_owner import NonFinancialReadOwner
from app.lib.ton_address import to_friendly_ton_address
from app.routes import nft_routes
from fastapi import HTTPException

pytestmark = pytest.mark.asyncio


def _wallet() -> str:
    raw = "0:" + ("11" * 32)
    return to_friendly_ton_address(raw)


async def test_has_vip_route_uses_valid_kwargs(monkeypatch):
    checker = AsyncMock(return_value=True)
    monkeypatch.setattr(
        nft_routes,
        "wallet_in_current_vip_registry",
        checker,
    )

    db = AsyncMock()
    result = await nft_routes.has_vip_nft(
        wallet=_wallet(),
        _owner=NonFinancialReadOwner(88, None),
        db=db,
    )

    checker.assert_awaited_once_with(db, wallet_address="0:" + ("11" * 32))
    assert result["collection"] == EFHC_VIP_NFT_COLLECTION_ADDRESS
    assert result["has_vip"] is True
    assert result["has_nft"] is True


async def test_has_vip_route_invalid_wallet_is_400(monkeypatch):
    checker = AsyncMock(return_value=True)
    monkeypatch.setattr(
        nft_routes,
        "wallet_in_current_vip_registry",
        checker,
    )

    with pytest.raises(HTTPException) as exc:
        await nft_routes.has_vip_nft(
            wallet="not-a-ton-address",
            _owner=NonFinancialReadOwner(88, None),
            db=AsyncMock(),
        )

    assert exc.value.status_code == 400
    checker.assert_not_awaited()
