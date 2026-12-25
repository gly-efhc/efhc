from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.identity.financial_owner import FinancialReadOwner
from app.routes import me_routes
from app.services import nft_check_service as nft
from app.services.admin import admin_vip_nft_service as admin_vip
from app.services.nft_check_service import (
    NftCheckService,
    _fetch_wallet_candidates_batch,
)


class _FakeResult:
    def __init__(self, rows: list[SimpleNamespace] | None = None):
        self._rows = rows or []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _WalletResolverDb:
    def __init__(self, *, binding_wallet: str | None) -> None:
        self.binding_wallet = binding_wallet
        self.queries: list[str] = []

    async def execute(self, sql, params=None):
        query = str(sql)
        self.queries.append(query)
        if "FROM efhc_core.wallet_bindings" in query:
            rows = (
                [SimpleNamespace(wallet_address=self.binding_wallet)]
                if self.binding_wallet
                else []
            )
            return _FakeResult(rows)
        raise AssertionError("unexpected query: " + query)


class _WalletBatchDb:
    def __init__(self, rows: list[SimpleNamespace]) -> None:
        self.rows = rows
        self.queries: list[str] = []

    async def execute(self, sql, params=None):
        query = str(sql)
        self.queries.append(query)
        assert "SELECT DISTINCT ON (wb.global_id)" in query
        assert "wallet_bindings" in query
        assert "users.ton_wallet" not in query
        return _FakeResult(self.rows)


@pytest.mark.asyncio
async def test_owned_vip_numbers_use_metadata_and_current_verified_wallets(monkeypatch):
    wallet = "0:" + "11" * 32
    other_wallet = "0:" + "22" * 32
    collection = "0:" + "33" * 32
    get_wallets = AsyncMock(side_effect=[[wallet], [wallet], [other_wallet]])
    monkeypatch.setattr(nft.NftCheckService, "get_wallets_for_user", get_wallets)
    monkeypatch.setattr(nft, "TON_NFT_COLLECTION", collection)

    def item(index: int, number: str, owner: str) -> dict:
        return {
            "address": f"0:{index:064x}",
            "index": index,
            "verified": True,
            "collection": {"address": collection},
            "owner": {"address": owner},
            "metadata": {"attributes": [{"trait_type": "NFT Number", "value": number}]},
        }

    first = [item(index, f"{index + 200:04d}", wallet) for index in range(100)]
    last = [item(100, "0005", wallet), item(101, "0000", wallet)]
    provider = AsyncMock(side_effect=[
        {"nft_items": first},
        {"nft_items": last},
        {"nft_items": [item(99, "0014", wallet)]},
    ])
    monkeypatch.setattr(nft, "_http_get_json", provider)
    db = AsyncMock()

    numbers = await nft.NftCheckService.read_owned_vip_numbers(db, 101)
    assert numbers == ["0005", *[f"{index:04d}" for index in range(200, 300)]]
    assert [call.args[1] for call in get_wallets.await_args_list] == [101, 101]
    assert [call.kwargs["params"]["offset"] for call in provider.await_args_list] == [0, 100]
    assert all(call.kwargs["params"]["collection"] == collection for call in provider.await_args_list)
    assert all(call.kwargs["headers"]["Cache-Control"] == "no-cache" for call in provider.await_args_list)

    with pytest.raises(nft.NftCheckError, match="owner or collection"):
        await nft.NftCheckService.read_owned_vip_numbers(db, 202)


@pytest.mark.asyncio
async def test_admin_vip_batch_uses_local_registry_and_reports_unavailable(monkeypatch):
    db = AsyncMock()
    monkeypatch.setattr(nft.crud, "count_wallet_owners", AsyncMock(
        return_value=SimpleNamespace(scalar=lambda: 2)))
    monkeypatch.setattr(nft.crud, "read_collection_observation_ready", AsyncMock(
        return_value=SimpleNamespace(scalar=lambda: False)))
    reconcile = AsyncMock(return_value=0)
    monkeypatch.setattr(nft.vip_registry_crud, "reconcile_registry_vip_status", reconcile)
    provider = AsyncMock(side_effect=AssertionError("unexpected provider call"))
    monkeypatch.setattr(nft, "_http_get_json", provider)
    audit = AsyncMock()
    monkeypatch.setattr(admin_vip.AdminLogger, "write", audit)
    result = await admin_vip.check_all_vip_nft_now(db, actor_global_id=88)
    assert (result["ok"], result["checked"], result["failed"], result["changed"]) == (False,0,2,0)
    reconcile.assert_awaited_once()
    provider.assert_not_awaited()
    assert audit.await_args.kwargs["details"] == "checked=0; failed=2; changed=0"


@pytest.mark.asyncio
async def test_canonical_wallet_binding_is_used_when_user_ton_wallet_empty():
    db = _WalletResolverDb(binding_wallet="EQ_CANONICAL_BINDING")

    wallet = await NftCheckService.get_wallet_for_user(db, global_id=1234567001)  # type: ignore[arg-type]

    assert wallet == "EQ_CANONICAL_BINDING"
    assert "wallet_bindings" in db.queries[0]
    assert len(db.queries) == 1


@pytest.mark.asyncio
async def test_wallet_resolver_has_no_users_legacy_fallback():
    db = _WalletResolverDb(binding_wallet=None)

    wallet = await NftCheckService.get_wallet_for_user(
        db, global_id=1234567002  # type: ignore[arg-type]
    )

    assert wallet is None
    assert len(db.queries) == 1
    assert "wallet_bindings" in db.queries[0]
    assert "FROM efhc_core.users" not in db.queries[0]


@pytest.mark.asyncio
async def test_account_summary_reads_current_vip_without_refresh(
    monkeypatch,
):
    user = SimpleNamespace(
        global_id=1234567890,
        username="tonconnect_user",
        is_vip=False,
        vip_checked_at=datetime.now(UTC) - timedelta(seconds=1200),
    )
    fake_db = AsyncMock()
    fake_result = SimpleNamespace(
        scalar_one_or_none=lambda: user
    )
    fake_db.execute.return_value = fake_result
    check_mock = AsyncMock(return_value=None)
    monkeypatch.setattr(nft, "check_user_vip_once", check_mock)
    owner = FinancialReadOwner(
        global_id=user.global_id,
        provider_tg_id=910004,
    )

    result = await me_routes.me(db=fake_db, owner=owner)

    check_mock.assert_not_awaited()
    fake_db.commit.assert_not_awaited()
    fake_db.refresh.assert_not_awaited()
    assert result["vip"] is False
    assert result["global_id"] == "1234567890"
    assert "tg_id" not in result


@pytest.mark.asyncio
async def test_batch_scheduler_includes_wallet_bindings_users():
    db = _WalletBatchDb(
        [
            SimpleNamespace(
                global_id=1234567005,
                wallet_address="EQ_BATCH_BINDING",
                wallet_source="wallet_bindings",
            )
        ]
    )

    candidates = await _fetch_wallet_candidates_batch(db, offset=0, limit=50)  # type: ignore[arg-type]

    assert [c.global_id for c in candidates] == [1234567005]
    assert candidates[0].wallet_address == "EQ_BATCH_BINDING"
    assert candidates[0].wallet_source == "wallet_bindings"


@pytest.mark.asyncio
async def test_batch_scheduler_has_no_duplicate_when_both_sources_exist():
    db = _WalletBatchDb(
        [
            SimpleNamespace(
                global_id=1234567006,
                wallet_address="EQ_CANONICAL_ONLY_ONCE",
                wallet_source="wallet_bindings",
            )
        ]
    )

    candidates = await _fetch_wallet_candidates_batch(db, offset=0, limit=50)  # type: ignore[arg-type]

    assert len(candidates) == 1
    assert candidates[0].global_id == 1234567006
    assert candidates[0].wallet_source == "wallet_bindings"

@pytest.mark.asyncio
async def test_v1_me_does_not_create_missing_user() -> None:
    fake_db = AsyncMock()
    fake_result = SimpleNamespace(
        scalar_one_or_none=lambda: None
    )
    fake_db.execute.return_value = fake_result
    owner = FinancialReadOwner(
        global_id=1234567890,
        provider_tg_id=910099,
    )

    with pytest.raises(Exception) as exc:
        await me_routes.me(db=fake_db, owner=owner)

    assert getattr(exc.value, "status_code", None) == 404
    assert getattr(exc.value, "detail", None) == "user_not_onboarded"
    fake_db.commit.assert_not_awaited()



@pytest.mark.asyncio
async def test_legacy_nft_observation_cannot_grant_or_revoke_account_vip(monkeypatch):
    db = AsyncMock()
    reconcile = AsyncMock(return_value=0)
    monkeypatch.setattr(nft.vip_registry_crud, "reconcile_registry_vip_status", reconcile)
    assert not await nft._write_users_is_vip(db, 101, True)
    assert not await nft._write_users_is_vip(db, 101, False)
    assert reconcile.await_count == 2
    for call in reconcile.await_args_list:
        assert call.args == (db,)
        assert call.kwargs == {"global_id": 101}


@pytest.mark.asyncio
async def test_admin_scan_reports_canonical_status_when_wallet_observation_disagrees(monkeypatch):
    db = AsyncMock()
    monkeypatch.setattr(NftCheckService, "check_user_vip", AsyncMock(return_value=
        nft.NftCheckResult(global_id=101, ton_wallet="verified-test-wallet", is_vip=True)))
    monkeypatch.setattr(nft, "_read_users_is_vip", AsyncMock(return_value=False))
    monkeypatch.setattr(nft.vip_registry_crud, "reconcile_registry_vip_status", AsyncMock(return_value=0))
    log = AsyncMock()
    monkeypatch.setattr(nft, "_try_write_vip_log", log)
    result = await nft.check_user_vip_once(db,global_id=101)
    assert result is not None and result.is_vip is False
    log.assert_not_awaited()


@pytest.mark.asyncio
async def test_user_vip_force_refresh_is_local(monkeypatch):
    db = AsyncMock()
    wallet, item = ("0:"+x*64 for x in ("a","1"))
    monkeypatch.setattr(NftCheckService,"get_wallets_for_user",AsyncMock(return_value=[wallet]))
    monkeypatch.setattr(nft.crud,"read_collection_vip_assets",AsyncMock(
        return_value=SimpleNamespace(fetchall=lambda:[SimpleNamespace(nft_address=item,nft_index=7)])))
    provider = AsyncMock(side_effect=AssertionError("unexpected provider call"))
    monkeypatch.setattr(nft,"_http_get_json",provider)
    result = await NftCheckService.check_user_vip(db,101,force_refresh=True)
    assert result.is_vip and result.source=="REGISTRY" and result.vip_assets[0].item_address==item
    assert not result.has_admin_nft
    provider.assert_not_awaited()


@pytest.mark.asyncio
async def test_collection_inventory_is_central_and_preserves_number_metadata(monkeypatch):
    from dataclasses import replace
    from app.integrations.vip_collection_api import SnapshotItem

    db = AsyncMock()
    wallet = nft.vip_number_inventory_crud.CUSTODY_WALLET
    external = "0:" + "a" * 64
    item, sold, admin, listed, zero = ("0:" + x * 64 for x in ("1", "2", "3", "4", "5"))
    candidates = [
        SimpleNamespace(nft_address=address, wallet_address=owner, tx_lt=7, on_sale=on_sale)
        for address, owner, on_sale in [
            (item, wallet, False), (sold, external, False),
            (admin, wallet, False), (listed, wallet, True), (zero, wallet, False),
        ]
    ]
    monkeypatch.setattr(nft.crud, "read_collection_number_candidates", AsyncMock(
        return_value=SimpleNamespace(fetchall=lambda: candidates)))
    observation = '{"kind":"observation_only","event_feed_checked":true,"items":5}'
    monkeypatch.setattr(nft.progress_crud, "read_ton_provider_progress", AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: observation)))
    monkeypatch.setattr(nft.vip_registry_crud, "try_collection_lock", AsyncMock(return_value=True))
    monkeypatch.setattr(nft.vip_number_inventory_crud, "admin_nft_addresses", lambda: {admin})
    provider = AsyncMock(side_effect=AssertionError("unexpected second provider call"))
    monkeypatch.setattr(nft, "_http_get_json", provider)
    snapshots = tuple(
        SnapshotItem(
            row.nft_address, index, row.wallet_address, None, row.on_sale, 7, number, "explicit",
        )
        for index, (row, number) in enumerate(
            zip(candidates, ["0912", "0913", "0914", "0915", "0000"]),
        )
    )
    publish = AsyncMock(return_value=1)
    monkeypatch.setattr(nft.vip_number_inventory_crud, "publish_stock", publish)
    assert await nft.refresh_collection_number_inventory(
        db, snapshots=snapshots, observation=observation,
    ) == 1
    publish.assert_awaited_once_with(
        db, observation=observation, stock={"0912": item}, occupied={"0913", "0914", "0915"},
    )
    provider.assert_not_awaited()
    with pytest.raises(nft.NftCheckError, match="Incomplete collection observation"):
        await nft.refresh_collection_number_inventory(db, snapshots=(), observation=observation)
    with pytest.raises(nft.NftCheckError, match="missing or ambiguous"):
        await nft.refresh_collection_number_inventory(
            db, observation=observation,
            snapshots=(replace(snapshots[0], number=None, number_status="missing"), *snapshots[1:]),
        )
    with pytest.raises(nft.NftCheckError, match="Ambiguous VIP number ownership"):
        await nft.refresh_collection_number_inventory(
            db, snapshots=(replace(snapshots[0], number="0913"), *snapshots[1:]),
            observation=observation,
        )
    with pytest.raises(nft.NftCheckError, match="candidates changed"):
        await nft.refresh_collection_number_inventory(
            db, snapshots=(replace(snapshots[0], wallet_address=external), *snapshots[1:]),
            observation=observation,
        )
    assert publish.await_count == 1
    provider.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_credential_rejects_non_owner_before_network(monkeypatch):
    provider = AsyncMock(side_effect=AssertionError("unexpected provider call"))
    monkeypatch.setattr(nft,"_http_get_json",provider)
    assert await NftCheckService.check_admin_credential(AsyncMock(),101,force_refresh=True) is None
    provider.assert_not_awaited()
