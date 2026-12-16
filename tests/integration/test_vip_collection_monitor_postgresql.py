"""Isolated PostgreSQL evidence/cursor atomicity and restart replay."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.integrations.vip_collection_api import SnapshotItem, Transfer
from app.crud.vip_registry_crud import (
    bootstrap_verified_bindings, current_direct_vip_global_ids,
    persist_verified_vip_window, stage_evidence, supersede,
)
from app.domain.temporal_energy import Interval, WalletPeriod
from app.services import vip_collection_monitor as monitor

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_collection_observation_is_idempotent_and_not_financial(
    db_clean, integration_session_factory, monkeypatch,
):
    factory = integration_session_factory
    monkeypatch.setattr(monitor, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TONCENTER_API_KEY="",
    ))
    item = "0:" + "1" * 64
    old = "0:" + "a" * 64
    new = "0:" + "b" * 64
    t = datetime.now(UTC).replace(microsecond=0)
    snapshot = (SnapshotItem(item, 0, new, new, False, 100),)
    events = (Transfer(item, old, new, 100, "c" * 64, t),)

    async def source(**kwargs):
        return snapshot, events

    monkeypatch.setattr(monitor, "read_collection", source)
    async with factory() as db:
        first = await monitor.observe_collection(db)
        await db.commit()
    assert first["new_transfers"] == 1
    assert not first["financial_coverage"]
    async with factory() as db:
        second = await monitor.observe_collection(db)
        await db.commit()
    assert second["new_transfers"] == 0
    async with factory() as db:
        counts = (await db.execute(text(
            "SELECT count(*) FILTER (WHERE source='snapshot' AND superseded_at IS NULL), "
            "count(*) FILTER (WHERE source='transfer') FROM efhc_core.vip_nft_owners"
        ))).one()
        assert tuple(counts) == (1, 1)
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_periods"
        ))).scalar_one() == 0

    async def unavailable(**kwargs):
        raise ValueError("incomplete provider response")

    monkeypatch.setattr(monitor, "read_collection", unavailable)
    async with factory() as db:
        with pytest.raises(ValueError):
            await monitor.observe_collection(db)
        await db.rollback()
    async with factory() as db:
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_nft_owners"
        ))).scalar_one() == 2


async def test_marketplace_custody_does_not_grant_vip_and_return_restores_candidate(
    db_clean, integration_session_factory,
):
    """Direct owner only; multiple NFTs are OR, unverified bindings excluded."""
    owner = "0:" + "a" * 64
    market = "0:" + "b" * 64
    unverified = "0:" + "c" * 64
    first = "0:" + "1" * 64
    second = "0:" + "2" * 64
    now = datetime.now(UTC)

    def snapshot(item, index, wallet, lt, *, sale=False):
        return {
            "nft_address": item, "nft_index": index, "wallet_address": wallet,
            "reported_real_owner": owner, "on_sale": sale, "source": "snapshot",
            "tx_lt": lt, "tx_hash": None, "old_wallet_address": None,
            "effective_at": None, "observed_at": now, "superseded_at": None,
        }

    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        other = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.wallet_bindings "
            "(global_id,wallet_address,is_active,proof_verified) "
            "VALUES (:gid,:wallet,TRUE,:verified)"
        ), [{"gid": gid, "wallet": owner, "verified": True},
            {"gid": other, "wallet": unverified, "verified": False}])
        await stage_evidence(db, [
            snapshot(first, 0, owner, 1),
            snapshot(second, 1, owner, 1),
            snapshot("0:" + "3" * 64, 2, unverified, 1),
        ])
        assert await current_direct_vip_global_ids(db) == {gid}

        async def move(item, index, wallet, lt, *, sale=False):
            row_id = (await db.execute(text(
                "SELECT id FROM efhc_core.vip_nft_owners "
                "WHERE nft_address=:item AND source='snapshot' AND superseded_at IS NULL"
            ), {"item": item})).scalar_one()
            await supersede(db, [row_id], now)
            await stage_evidence(db, [snapshot(item, index, wallet, lt, sale=sale)])

        await move(first, 0, market, 2, sale=True)
        assert await current_direct_vip_global_ids(db) == {gid}
        await move(second, 1, market, 2, sale=True)
        assert await current_direct_vip_global_ids(db) == set()
        await move(first, 0, owner, 3)
        assert await current_direct_vip_global_ids(db) == {gid}
        await db.execute(text(
            "UPDATE efhc_core.wallet_bindings SET is_active=FALSE WHERE global_id=:gid"
        ), {"gid": gid})
        assert await current_direct_vip_global_ids(db) == set()
        assert not (await db.execute(text(
            "SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one()
        await db.rollback()


async def test_bootstrap_existing_verified_bindings_once(
    db_clean, integration_session_factory,
):
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.wallet_bindings "
            "(global_id,wallet_address,is_active,proof_verified) "
            "VALUES (:gid,:addr,:active,:verified)"
        ), [
            {"gid": gid, "addr": "0:" + "a" * 64, "active": True, "verified": True},
            {"gid": gid, "addr": "0:" + "b" * 64, "active": False, "verified": True},
            {"gid": gid, "addr": "0:" + "c" * 64, "active": True, "verified": False},
        ])
        assert await bootstrap_verified_bindings(db) == 1
        assert await bootstrap_verified_bindings(db) == 0
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_wallet_binding_history "
            "WHERE global_id=:gid AND eligible_until IS NULL"
        ), {"gid": gid})).scalar_one() == 1
        await db.rollback()


async def test_materialize_verified_owner_union_prefix_and_replay(
    db_clean, integration_session_factory,
):
    t = datetime(2026, 1, 1, tzinfo=UTC)
    w1, w2 = "0:" + "a" * 64, "0:" + "b" * 64

    def at(seconds):
        return t + timedelta(seconds=seconds)

    def period(wallet, start, end):
        return WalletPeriod(wallet, Interval(at(start), at(end)))

    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.vip_wallet_binding_history "
            "(global_id,wallet_address,eligible_from,eligible_until) "
            "VALUES (:gid,:wallet,:start,:end)"
        ), [
            {"gid": gid, "wallet": w1, "start": at(2), "end": at(8)},
            {"gid": gid, "wallet": w2, "start": at(5), "end": None},
        ])
        first = Interval(at(0), at(10))
        evidence = (period(w1, 0, 7), period(w2, 6, 10))
        assert await persist_verified_vip_window(db, window=first, ownership=evidence) == 1
        assert await persist_verified_vip_window(db, window=first, ownership=evidence) == 0
        second = Interval(at(10), at(20))
        assert await persist_verified_vip_window(
            db, window=second, ownership=(period(w2, 10, 12), period(w2, 15, 20)),
        ) == 2
        rows = (await db.execute(text(
            "SELECT vip_from,vip_until,prefix_us FROM efhc_core.vip_periods "
            "WHERE global_id=:gid ORDER BY vip_from"
        ), {"gid": gid})).all()
        assert [tuple(row) for row in rows] == [
            (at(2), at(12), 0), (at(15), at(20), 10_000_000),
        ]
        assert await persist_verified_vip_window(db, window=first, ownership=evidence) == 0
        with pytest.raises(ValueError, match="requires reconciliation"):
            await persist_verified_vip_window(
                db, window=Interval(at(12), at(15)), ownership=(period(w2, 12, 15),),
            )
        assert not (await db.execute(text(
            "SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one()
        await db.rollback()


async def test_snapshot_high_watermark_survives_unchanged_owner_and_rejects_stale_state(
    db_clean, integration_session_factory, monkeypatch,
):
    """A newer same-owner snapshot must still advance the item's LT."""
    monkeypatch.setattr(monitor,"get_settings",lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TONCENTER_API_KEY="",
    ))
    item, owner, other = ("0:" + x * 64 for x in ("1","a","b"))
    snapshots = (SnapshotItem(item,0,owner,owner,False,100),)
    async def source(**kwargs):
        return snapshots, ()
    monkeypatch.setattr(monitor,"read_collection",source)
    async with integration_session_factory() as db:
        await monitor.observe_collection(db)
        await db.commit()
        snapshots = (SnapshotItem(item,0,owner,owner,False,120),)
        same = await monitor.observe_collection(db)
        assert same["changed_wallets"] == 0
        await db.commit()
        async def current():
            return (await db.execute(text(
                "SELECT wallet_address,tx_lt FROM efhc_core.vip_nft_owners "
                "WHERE source='snapshot' AND superseded_at IS NULL"
            ))).one()
        assert tuple(await current()) == (owner,120)
        await db.rollback()
        snapshots = (SnapshotItem(item,0,other,other,False,110),)
        with pytest.raises(ValueError,match="stale or conflicting collection snapshot"):
            await monitor.observe_collection(db)
        await db.rollback()
        assert tuple(await current()) == (owner,120)
        await db.rollback()
