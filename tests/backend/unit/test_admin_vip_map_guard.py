import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import shop_service as shop


def test_vip_map_status_transitions_protect_claims_and_reservations(monkeypatch):
    async def run():
        writes = []
        occupied = False
        fresh = True

        async def lock(*args, **kwargs):
            return None

        async def read_stock(*args, **kwargs):
            return shop.vip_number_inventory_crud.VipNumberStock(
                fresh, {"0001"} if fresh and not occupied else set(),
                {"0001"} if occupied else set(),
            )

        async def write(_db, params):
            writes.append(params["active"])

        async def read(*args, **kwargs):
            return None

        monkeypatch.setattr(shop.vip_number_inventory_crud, "lock_number", lock)
        monkeypatch.setattr(shop.vip_number_inventory_crud, "read_stock", read_stock)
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
        fresh = False
        with pytest.raises(ValueError, match="VIP_NUMBER_NOT_AVAILABLE"):
            await shop._set_locked_item_status(
                None, row("hidden"), status="live", active=True,
            )
        fresh = True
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


def test_verified_stock_projection_excludes_admin_and_stale_snapshot(monkeypatch):
    async def run():
        inventory = shop.vip_number_inventory_crud
        admin = "0:" + "2" * 64
        configured = {admin}
        observation = '{"kind":"observation_only","items":3}'
        monkeypatch.setattr(inventory, "admin_nft_addresses", lambda: configured)
        assert inventory.parse_ton_address(
            "UQBHlWFpWf9cPqwdrn23zFbuVe7DTDrJC6UvgIakDXmg4As2"
        ).raw == inventory.CUSTODY_WALLET
        all_numbers = {f"{index:04d}" for index in range(1, 10000)}
        assert inventory._decode_numbers(inventory._encode_numbers(all_numbers)) == all_numbers
        available = inventory._encode_numbers({"0001"})
        occupied = inventory._encode_numbers({"0002", "0003", "9999"})
        assert len(available) == len(occupied) == 1668
        row = {
            "stock_value": json.dumps({
                "observation": observation,
                "admin_sha256": inventory._address_fingerprint(configured),
                "bitsets_sha256": inventory._bitset_digest(available, occupied),
            }),
            "available_value": available, "occupied_value": occupied,
            "observation_value": observation,
            "age_seconds": 0,
        }
        db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(
            mappings=lambda: SimpleNamespace(first=lambda: row),
        )))
        stock = await inventory.read_stock(db)
        assert stock.fresh and stock.available == {"0001"}
        assert stock.occupied == {"0002", "0003", "9999"}
        assert "0004" not in stock.available and "0004" not in stock.occupied
        configured.add("0:" + "3" * 64)
        assert not (await inventory.read_stock(db)).fresh
        configured.remove("0:" + "3" * 64)
        row["occupied_value"] = available
        assert not (await inventory.read_stock(db)).fresh
        row["occupied_value"] = occupied
        row["observation_value"] = "different observation"
        stock = await inventory.read_stock(db)
        assert not stock.fresh and not stock.available
        row["observation_value"] = observation
        row["age_seconds"] = 9999999
        stock = await inventory.read_stock(db)
        assert not stock.fresh and not stock.available

    asyncio.run(run())


def test_reserved_admin_nft_is_protected_even_without_active_nft_access(monkeypatch):
    inventory = shop.vip_number_inventory_crud
    expected = "0:efbd908c12ce5620eadd3b8afe17d366b32114e47c95374ba8d727c0a8b1b7ab"
    monkeypatch.setattr(inventory, "get_settings", lambda: SimpleNamespace(TON_ADMIN_NFT_IDS=[]))
    assert inventory.admin_nft_addresses() == {expected}
    additional = "0:" + "2" * 64
    monkeypatch.setattr(inventory, "get_settings", lambda: SimpleNamespace(TON_ADMIN_NFT_IDS=[additional]))
    assert inventory.admin_nft_addresses() == {expected, additional}
