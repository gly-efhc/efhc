from __future__ import annotations

from app.models.panels_models import Panel
from app.models.transactions_models import EfhcTransferLog
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession


async def read_bank_export_batch(
    db: AsyncSession,
    before_id: int | None,
    batch_limit: int,
    *,
    global_id: int | None = None,
):
    stmt = (
        select(
            EfhcTransferLog.id,
            EfhcTransferLog.created_at,
            EfhcTransferLog.global_id,
            EfhcTransferLog.system_entity,
            EfhcTransferLog.direction,
            EfhcTransferLog.balance_type,
            EfhcTransferLog.amount,
            EfhcTransferLog.reason,
            EfhcTransferLog.idempotency_key,
        )
        .where(EfhcTransferLog.system_entity == "BANK_EFHC")
        .order_by(desc(EfhcTransferLog.id))
        .limit(int(batch_limit))
    )
    if global_id is not None:
        stmt = stmt.where(EfhcTransferLog.global_id == global_id)
    if before_id is not None:
        stmt = stmt.where(EfhcTransferLog.id < before_id)
    return await db.execute(stmt)


async def read_panel_export_batch(
    db: AsyncSession,
    before_id: int | None,
    batch_limit: int,
    *,
    global_id: int | None = None,
):
    stmt = (
        select(
            Panel.id,
            Panel.public_id,
            Panel.global_id,
            Panel.is_active,
            Panel.created_at,
            Panel.activated_at,
            Panel.expires_at,
            Panel.archived_at,
            Panel.generated_kwh,
            Panel.base_gen_per_sec,
            Panel.meta,
        )
        .order_by(desc(Panel.id))
        .limit(int(batch_limit))
    )
    if global_id is not None:
        stmt = stmt.where(Panel.global_id == global_id)
    if before_id is not None:
        stmt = stmt.where(Panel.id < before_id)
    return await db.execute(stmt)
