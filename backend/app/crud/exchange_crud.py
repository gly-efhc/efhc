from __future__ import annotations

from typing import Any

from app.models.user_models import User
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_energy_snapshot(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
        SELECT COALESCE(total_generated_kwh, 0),
               COALESCE(exchanged_kwh_total, 0),
               COALESCE(meta->>'temporal_energy_enabled','false')='true'
          FROM efhc_core.users
         WHERE global_id = :owner
        """
        ),
        params,
    )


async def read_user_exchange_state(
    db: AsyncSession, *, global_id: int, for_update: bool
):
    condition = User.global_id == int(global_id)
    stmt = select(
        User.total_generated_kwh,
        User.exchanged_kwh_total,
        User.main_balance,
        User.meta,
    ).where(condition)
    if for_update:
        stmt = stmt.with_for_update()

    return await db.execute(stmt)


async def read_log_marker(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            SELECT COALESCE(meta, '{}'::jsonb)
            FROM efhc_core.efhc_transfers_log
            WHERE id = :lid
            """
        ),
        params,
    )


async def read_log_amount(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                SELECT COALESCE(amount, 0)
                FROM efhc_core.efhc_transfers_log
                WHERE id = :lid
                """
        ),
        params,
    )


async def read_balances_brief(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
        SELECT COALESCE(main_balance, 0),
               COALESCE(bonus_balance, 0),
               COALESCE(available_kwh, 0),
               COALESCE(total_generated_kwh, 0),
               COALESCE(meta->>'temporal_energy_enabled','false')='true'
          FROM efhc_core.users
         WHERE global_id = :owner
        """
        ),
        params,
    )


async def sum_available_energy(db: AsyncSession):
    return await db.execute(
        text(
            "SELECT COALESCE(SUM(available_kwh),0) FROM efhc_core.users"
        )
    )


async def count_zero_available_users(db: AsyncSession):
    return await db.execute(
        text(
            "SELECT COUNT(*) FROM efhc_core.users "
            "WHERE COALESCE(available_kwh,0)=0"
        )
    )
