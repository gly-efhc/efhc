"""Final 0001 PostgreSQL ownership contract for extended domains."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration


@pytest.mark.asyncio
async def test_final_0001_extended_domain_owner_contract(
    db_session: AsyncSession,
) -> None:
    """Real migrated PostgreSQL, not the retired 0012→0011 transition."""
    assert (await db_session.execute(text(
        "SELECT version_num FROM efhc_core.alembic_version"
    ))).scalar_one() == "0001"

    owner_a, owner_b = [
        int((await db_session.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES RETURNING global_id"
        ))).scalar_one())
        for _ in range(2)
    ]
    assert owner_a != owner_b

    # Both provider-neutral accounts can own the same skin and use the same
    # shop idempotency key. Ownership is exclusively canonical Global ID.
    inserts = (
        (
            "INSERT INTO efhc_core.shop_orders "
            "(global_id, type, status, idempotency_key) "
            "VALUES (:gid, 'NFT', 'PENDING', 'extended-domain-owner')",
            "fk_shop_orders_global_users_global_id",
            "uq_shop_orders_global_id_idempotency",
        ),
        (
            "INSERT INTO efhc_core.user_skins (global_id, skin_id) "
            "VALUES (:gid, 2)",
            "fk_user_skins_global_users_global_id",
            "uq_user_skins_global_skin",
        ),
        (
            "INSERT INTO efhc_core.user_cosmetics "
            "(global_id, active_skin_id) VALUES (:gid, 2)",
            "fk_user_cosmetics_global_users_global_id",
            "uq_user_cosmetics_global_id",
        ),
    )
    for statement, fk, uniqueness in inserts:
        for gid in (owner_a, owner_b):
            await db_session.execute(text(statement), {"gid": gid})

        # The same owner cannot create a duplicate, and an unregistered
        # canonical owner cannot write into any extended-domain table.
        with pytest.raises(IntegrityError) as duplicate:
            async with db_session.begin_nested():
                await db_session.execute(
                    text(statement), {"gid": owner_a}
                )
        assert uniqueness in str(duplicate.value)
        with pytest.raises(IntegrityError) as orphan:
            async with db_session.begin_nested():
                await db_session.execute(
                    text(statement), {"gid": 9_999_999_999}
                )
        assert fk in str(orphan.value)

    orders = (await db_session.execute(text(
        "SELECT global_id FROM efhc_core.shop_orders ORDER BY global_id"
    ))).scalars().all()
    skins = (await db_session.execute(text(
        "SELECT global_id, skin_id FROM efhc_core.user_skins "
        "ORDER BY global_id"
    ))).all()
    cosmetics = (await db_session.execute(text(
        "SELECT global_id, active_skin_id FROM efhc_core.user_cosmetics "
        "ORDER BY global_id"
    ))).all()
    owners = sorted((owner_a, owner_b))
    assert orders == owners
    assert [tuple(row) for row in skins] == [
        (gid, 2) for gid in owners
    ]
    assert [tuple(row) for row in cosmetics] == [
        (gid, 2) for gid in owners
    ]

    # Shop history cannot be erased through an owner DELETE.
    with pytest.raises(IntegrityError) as deletion:
        async with db_session.begin_nested():
            await db_session.execute(text(
                "DELETE FROM efhc_core.users WHERE global_id=:gid"
            ), {"gid": owner_a})
    assert "fk_shop_orders_global_users_global_id" in str(deletion.value)
    assert (await db_session.execute(text(
        "SELECT count(*) FROM efhc_core.shop_orders "
        "WHERE global_id=:gid"
    ), {"gid": owner_a})).scalar_one() == 1
