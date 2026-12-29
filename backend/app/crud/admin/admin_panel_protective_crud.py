from __future__ import annotations

from datetime import datetime
from typing import Any

from app.models.panels_models import Panel, panel_is_operational_clause
from sqlalchemy import bindparam, func, select, text
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession


async def read_legacy_activation_metadata(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
            """
            SELECT meta
              FROM efhc_core.efhc_transfers_log
             WHERE global_id = :global_id
               AND reason = 'panel_activation'
               AND meta IS NOT NULL
             ORDER BY id DESC
            """
        ), params)


async def read_initial_activation_metadata(db: AsyncSession, owner_ids: list[int]):
    return await db.execute(text(
        "SELECT global_id, meta FROM efhc_core.efhc_transfers_log "
        "WHERE global_id IN :owner_ids AND reason = 'panel_activation' "
        "AND meta IS NOT NULL"
    ).bindparams(bindparam("owner_ids", expanding=True)), {"owner_ids": owner_ids})


async def lock_panel(db: AsyncSession, panel_id: int) -> Result[Panel]:
    return await db.execute(select(Panel).where(Panel.id == int(panel_id)).with_for_update())


async def lock_owner_energy_state(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
                """
                SELECT global_id, is_vip, main_balance, bonus_balance,
                       total_generated_kwh, exchanged_kwh_total, available_kwh
                  FROM efhc_core.users
                 WHERE global_id = :global_id
                 FOR UPDATE
                """
            ), params)


async def count_active_operational_panels(db: AsyncSession, global_id: int, now: datetime):
    return await db.execute(select(func.count(Panel.id)).where(
        Panel.global_id == int(global_id),
        Panel.is_active.is_(True),
        Panel.expires_at > now,
        panel_is_operational_clause(),
    ))


async def read_panel_owner_global_id(db: AsyncSession, panel_id: int):
    return await db.execute(select(Panel.global_id).where(Panel.id == int(panel_id)))


async def write_owner_energy_void(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(text(
            """
            UPDATE efhc_core.users
               SET total_generated_kwh = :total_generated_kwh,
                   exchanged_kwh_total = :exchanged_kwh_total,
                   updated_at = NOW()
             WHERE global_id = :global_id
            """
        ), params)
