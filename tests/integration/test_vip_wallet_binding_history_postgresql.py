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
