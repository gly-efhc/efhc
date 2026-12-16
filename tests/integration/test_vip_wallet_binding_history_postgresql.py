"""Cycle 0070: prospective binding history in isolated PostgreSQL."""
import pytest
from sqlalchemy import text

from app.crud.vip_registry_crud import (
    capture_verified_binding, close_ineligible_bindings,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_verified_binding_history_is_transactional_and_idempotent(
    db_clean, integration_session_factory,
):
    wallet = "0:" + "a" * 64
    other = "0:" + "b" * 64
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()

        async def bind(address, verified=True):
            return (await db.execute(text(
                "INSERT INTO efhc_core.wallet_bindings "
                "(global_id,wallet_address,is_active,proof_verified) "
                "VALUES (:gid,:addr,TRUE,:verified) RETURNING id"
            ), {"gid": gid, "addr": address, "verified": verified})).scalar_one()

        async def intervals():
            return (await db.execute(text(
                "SELECT wallet_address,eligible_from,eligible_until "
                "FROM efhc_core.vip_wallet_binding_history "
                "WHERE global_id=:gid ORDER BY eligible_from,id"
            ), {"gid": gid})).all()

        wid = await bind(wallet)
        other_id = await bind(other)
        assert await capture_verified_binding(db, global_id=gid, wallet_id=wid)
        assert not await capture_verified_binding(db, global_id=gid, wallet_id=wid)
        assert await capture_verified_binding(db, global_id=gid, wallet_id=other_id)
        initial = await intervals()
        assert len(initial) == 2
        assert all(row.eligible_until is None for row in initial)

        # No closure merely because reconciliation was requested.
        await close_ineligible_bindings(db, global_id=gid)
        assert await intervals() == initial

        await db.execute(text(
            "DELETE FROM efhc_core.wallet_bindings WHERE id=:wid"
        ), {"wid": wid})
        await close_ineligible_bindings(db, global_id=gid, wallet_address=wallet)
        closed = await intervals()
        first = next(row for row in closed if row.wallet_address == wallet)
        second = next(row for row in closed if row.wallet_address == other)
        assert first.eligible_from < first.eligible_until
        assert second.eligible_until is None

        await close_ineligible_bindings(db, global_id=gid, wallet_address=wallet)
        assert await intervals() == closed
        rebind = await bind(wallet)
        assert await capture_verified_binding(db, global_id=gid, wallet_id=rebind)
        rows = await intervals()
        assert len(rows) == 3
        assert rows[-1].eligible_from >= first.eligible_until

        await db.execute(text(
            "UPDATE efhc_core.wallet_bindings SET is_active=FALSE WHERE global_id=:gid"
        ), {"gid": gid})
        await close_ineligible_bindings(db, global_id=gid)
        assert all(row.eligible_until is not None for row in await intervals())
        assert not (await db.execute(text(
            "SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one()
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_periods WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one() == 0
        await db.rollback()

    async with integration_session_factory() as db:
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_wallet_binding_history WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one() == 0


async def test_unverified_wallet_cannot_open_history(
    db_clean, integration_session_factory,
):
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        wid = (await db.execute(text(
            "INSERT INTO efhc_core.wallet_bindings "
            "(global_id,wallet_address,is_active,proof_verified) "
            "VALUES (:gid,:addr,TRUE,FALSE) RETURNING id"
        ), {"gid": gid, "addr": "0:" + "c" * 64})).scalar_one()
        with pytest.raises(ValueError, match="verified wallet binding"):
            await capture_verified_binding(db, global_id=gid, wallet_id=wid)
        await db.rollback()


async def test_cached_registry_status_immediate_multiple_wallets_and_financial_separation(
    db_clean, integration_session_factory,
):
    from datetime import UTC, datetime
    from app.crud import vip_registry_crud as registry

    vip_wallet = "0:" + "d" * 64
    other_wallet = "0:" + "e" * 64
    market = "0:" + "f" * 64
    item = "0:" + "1" * 64
    now = datetime.now(UTC)
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active,main_balance) VALUES (true,3) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.app_settings(key,value) "
            "VALUES ('scheduler.vip_collection.observation','{}')"
        ))
        await registry.stage_evidence(db, [{
            "nft_address":item,"nft_index":0,"wallet_address":vip_wallet,
            "reported_real_owner":vip_wallet,"on_sale":False,"source":"snapshot",
            "tx_lt":1,"tx_hash":None,"old_wallet_address":None,
            "effective_at":None,"observed_at":now,"superseded_at":None,
        }])
        async def bind(wallet):
            wid = (await db.execute(text(
                "INSERT INTO efhc_core.wallet_bindings(global_id,wallet_address,is_active,proof_verified) "
                "VALUES (:gid,:wallet,true,true) RETURNING id"
            ), {"gid":gid,"wallet":wallet})).scalar_one()
            await registry.capture_verified_binding(db,global_id=gid,wallet_id=wid)
            return wid
        async def flag():
            return (await db.execute(text(
                "SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"
            ), {"gid":gid})).scalar_one()
        await bind(other_wallet)
        assert await registry.reconcile_registry_vip_status(db,global_id=gid)==0
        assert not await flag()
        wid = await bind(vip_wallet)
        assert await registry.reconcile_registry_vip_status(db,global_id=gid)==1
        assert await flag()
        assert await registry.reconcile_registry_vip_status(db,global_id=gid)==0
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_periods WHERE global_id=:gid"
        ), {"gid":gid})).scalar_one()==0
        await db.execute(text(
            "DELETE FROM efhc_core.wallet_bindings WHERE id=:wid"
        ), {"wid":wid})
        await registry.close_ineligible_bindings(db,global_id=gid,wallet_address=vip_wallet)
        assert await registry.reconcile_registry_vip_status(db,global_id=gid)==1
        assert not await flag()
        await bind(vip_wallet)
        assert await registry.reconcile_registry_vip_status(db,global_id=gid)==1
        row_id = (await db.execute(text(
            "SELECT id FROM efhc_core.vip_nft_owners WHERE nft_address=:item AND superseded_at IS NULL"
        ), {"item":item})).scalar_one()
        await registry.supersede(db,[row_id],now)
        await registry.stage_evidence(db, [{
            "nft_address":item,"nft_index":0,"wallet_address":market,
            "reported_real_owner":vip_wallet,"on_sale":True,"source":"snapshot",
            "tx_lt":2,"tx_hash":None,"old_wallet_address":None,
            "effective_at":None,"observed_at":now,"superseded_at":None,
        }])
        assert await registry.reconcile_registry_vip_status(db)==1
        assert not await flag()
        assert (await db.execute(text(
            "SELECT main_balance FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid":gid})).scalar_one()==3
        await db.rollback()


async def test_history_finalization_defers_inflight_verified_binding(
    db_clean, integration_session_factory,
):
    """The cursor writer cannot pass a not-yet-committed history event."""
    from app.crud import vip_registry_crud as registry
    async with integration_session_factory() as writer:
        gid = (await writer.execute(text(
            "INSERT INTO efhc_core.users(is_active) VALUES(true) RETURNING global_id"
        ))).scalar_one()
        wid = (await writer.execute(text(
            "INSERT INTO efhc_core.wallet_bindings(global_id,wallet_address,is_active,proof_verified) "
            "VALUES(:gid,:addr,true,true) RETURNING id"
        ), {"gid":gid,"addr":"0:"+"d"*64})).scalar_one()
        assert await registry.capture_verified_binding(writer,global_id=gid,wallet_id=wid)
        async with integration_session_factory() as finalizer:
            assert not await registry.try_binding_history_finalization_lock(finalizer)
            await finalizer.rollback()
            await writer.commit()
            assert await registry.try_binding_history_finalization_lock(finalizer)
            history = (await finalizer.execute(text(
                "SELECT count(*) FROM efhc_core.vip_wallet_binding_history WHERE global_id=:gid"
            ), {"gid":gid})).scalar_one()
            assert history == 1
            await finalizer.rollback()
        await writer.execute(text(
            "UPDATE efhc_core.wallet_bindings SET is_active=false WHERE id=:wid"
        ), {"wid":wid})
        await registry.close_ineligible_bindings(writer,global_id=gid)
        async with integration_session_factory() as finalizer:
            assert not await registry.try_binding_history_finalization_lock(finalizer)
            await finalizer.rollback()
            await writer.commit()
            assert await registry.try_binding_history_finalization_lock(finalizer)
            closed = (await finalizer.execute(text(
                "SELECT eligible_until IS NOT NULL FROM efhc_core.vip_wallet_binding_history WHERE global_id=:gid"
            ), {"gid":gid})).scalar_one()
            assert closed
            await finalizer.rollback()
