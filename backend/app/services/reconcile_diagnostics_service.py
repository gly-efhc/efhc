from __future__ import annotations

from app.crud import reconcile_diagnostics_crud as crud
from sqlalchemy.ext.asyncio import AsyncSession


async def summarize_reconcile_diagnostics(
    db: AsyncSession,
    *,
    hours: int,
) -> dict[str, int]:
    rows = await crud.read_status_counts(db, hours=hours)
    summary: dict[str, int] = {}
    for status, cnt in rows:
        summary[f"status:{status}"] = int(cnt or 0)

    rows2 = await crud.read_unmatched_counts(db, hours=hours)
    for reason, cnt in rows2:
        summary[f"unmatched:{reason}"] = int(cnt or 0)
    return summary
