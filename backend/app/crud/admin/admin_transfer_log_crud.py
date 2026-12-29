from __future__ import annotations

from datetime import datetime

from app.models.transactions_models import EfhcTransferLog
from sqlalchemy import and_, desc, literal, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession


async def list_transfer_rows(
    db: AsyncSession,
    *,
    global_id: str | None,
    reason_s: str,
    limit: int,
    before: tuple[datetime, int] | None,
    since: datetime | None = None,
):
    params_limit = int(limit) + 1

    filters = []

    if global_id is not None:
        filters.append(EfhcTransferLog.global_id == int(global_id))

    if reason_s:
        filters.append(EfhcTransferLog.reason.ilike(f"%{reason_s}%"))

    if since is not None:
        filters.append(EfhcTransferLog.created_at >= since)

    if before is not None:
        dt, c_id = before
        filters.append(
            tuple_(EfhcTransferLog.created_at, EfhcTransferLog.id)
            < tuple_(literal(dt), literal(int(c_id)))
        )

    stmt = (
        select(
            EfhcTransferLog.id,
            EfhcTransferLog.global_id,
            EfhcTransferLog.system_entity,
            EfhcTransferLog.amount,
            EfhcTransferLog.direction,
            EfhcTransferLog.balance_type,
            EfhcTransferLog.reason,
            EfhcTransferLog.idempotency_key,
            EfhcTransferLog.meta,
            EfhcTransferLog.created_at,
        )
        .order_by(
            desc(EfhcTransferLog.created_at),
            desc(EfhcTransferLog.id),
        )
        .limit(params_limit)
    )

    if filters:
        stmt = stmt.where(and_(*filters))

    r = await db.execute(stmt)
    rows = r.all()
    return rows
