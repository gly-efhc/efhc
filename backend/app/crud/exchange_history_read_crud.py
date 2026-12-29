from __future__ import annotations

from datetime import UTC, datetime

from app.models.transactions_models import EfhcTransferLog
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession


async def read_exchange_history(
    db: AsyncSession,
    *,
    global_id: int,
    limit: int,
    ts_lt: int | None,
    id_lt: int | None,
):
    stmt = (
        select(
            EfhcTransferLog.id,
            EfhcTransferLog.created_at,
            EfhcTransferLog.amount,
            EfhcTransferLog.reason,
        )
        .where(
            EfhcTransferLog.global_id == global_id,
            EfhcTransferLog.direction == "credit",
            EfhcTransferLog.reason == "exchange_kwh_to_efhc",
        )
        .order_by(
            EfhcTransferLog.created_at.desc(),
            EfhcTransferLog.id.desc(),
        )
        .limit(int(limit) + 1)
    )
    if ts_lt is not None and id_lt is not None:
        cutoff_dt = datetime.fromtimestamp(ts_lt, UTC)
        stmt = stmt.where(
            or_(
                EfhcTransferLog.created_at < cutoff_dt,
                and_(
                    EfhcTransferLog.created_at == cutoff_dt,
                    EfhcTransferLog.id < id_lt,
                ),
            )
        )

    row = await db.execute(stmt)

    fetched = row.fetchall()
    return fetched
