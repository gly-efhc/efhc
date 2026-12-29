from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.utils_core import format_decimal_str
from app.crud.admin.admin_transfer_log_crud import list_transfer_rows
from app.deps import d8
from app.schemas.admin.admin_transfer_log_schemas import (
    TransferLogItem,
    TransferLogsOut,
)
from app.utils.cursor_codec import encode_cursor
from sqlalchemy.ext.asyncio import AsyncSession


def _iso(dt: Any) -> str:
    if isinstance(dt, datetime):
        return dt.isoformat()
    if dt is None:
        return ""
    return str(dt)


async def list_transfers(
    db: AsyncSession,
    *,
    global_id: str | None,
    reason: str,
    limit: int,
    before: tuple[datetime, int] | None,
    since: datetime | None = None,
) -> TransferLogsOut:
    reason_s = (reason or "").strip()
    if since is None:
        rows = await list_transfer_rows(
            db,
            global_id=global_id,
            reason_s=reason_s,
            limit=limit,
            before=before,
        )
    else:
        rows = await list_transfer_rows(
            db,
            global_id=global_id,
            reason_s=reason_s,
            limit=limit,
            before=before,
            since=since,
        )
    items: list[TransferLogItem] = []
    next_cursor: str | None = None

    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = encode_cursor(
            {
                "created_at": _iso(last.created_at),
                "id": int(last.id),
            }
        )

    for row in rows:
        items.append(
            TransferLogItem(
                id=int(row.id),
                global_id=(
                    f"{int(row.global_id):010d}"
                    if row.global_id is not None
                    else None
                ),
                system_entity=(
                    str(row.system_entity)
                    if row.system_entity is not None
                    else None
                ),
                amount=format_decimal_str(d8(row.amount)),
                direction=str(row.direction),
                balance_type=str(row.balance_type),
                reason=str(row.reason),
                idempotency_key=str(row.idempotency_key),
                meta=row.meta,
                created_at=_iso(row.created_at),
            )
        )

    return TransferLogsOut(
        ok=True,
        items=items,
        next_cursor=next_cursor,
    )
