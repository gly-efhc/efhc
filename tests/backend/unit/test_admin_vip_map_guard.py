import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.services import shop_service as shop


def test_vip_map_status_transitions_protect_claims_and_reservations(monkeypatch):
    async def run():
        writes = []
        occupied = False

        async def lock(*args, **kwargs):
            return None

        async def is_occupied(*args, **kwargs):
            return occupied

        async def write(_db, params):
            writes.append(params["active"])

        async def read(*args, **kwargs):
            return None

        monkeypatch.setattr(shop.vip_number_inventory_crud, "lock_number", lock)
        monkeypatch.setattr(shop.vip_number_inventory_crud, "is_occupied", is_occupied)
        monkeypatch.setattr(shop.crud, "write_item_status", write)
        monkeypatch.setattr(shop, "_admin_get_item_row", read)
        monkeypatch.setattr(shop, "_admin_append_item_history", lock)
        monkeypatch.setattr(shop, "_admin_item_snapshot", lambda row: {})
        monkeypatch.setattr(
            shop, "_item_to_dto",
            lambda row: SimpleNamespace(
                code=row["sku"], title="EFHC VIP NFT #0001",
                item_type=shop.ITEM_TYPE_NFT_VIP_NUMBER,
            ),
        )

        def row(status, **extra):
            return {
                "sku": "EFHC_VIP_NFT_ANY_NUMBER_0001",
                "is_active": status == "live",
                "extra": {"status": status, **extra},
            }

        await shop._set_locked_item_status(
            None, row("live"), status="hidden", active=False,
        )
        await shop._set_locked_item_status(
            None, row("hidden"), status="live", active=True,
        )
        assert writes == [False, True]

        occupied = True
        for previous, target in [("live", "hidden"), ("hidden", "live")]:
            with pytest.raises(ValueError, match="VIP_NUMBER_ALREADY_SOLD"):
                await shop._set_locked_item_status(
                    None, row(previous), status=target, active=target == "live",
                )
        occupied = False
        with pytest.raises(ValueError, match="VIP_NUMBER_ALREADY_SOLD"):
            await shop._set_locked_item_status(
                None, row("live", **{shop.VIP_NUMBER_CLAIM_KEY: {"global_id": "0000016003"}}),
                status="hidden", active=False,
            )
        with pytest.raises(ValueError, match="VIP_NUMBER_RESERVED"):
            await shop._set_locked_item_status(
                None, row("live", **{shop.VIP_NUMBER_RESERVATION_KEY: {
                    "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
                }}), status="hidden", active=False,
            )
        assert writes == [False, True]

    asyncio.run(run())
