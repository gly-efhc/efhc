from __future__ import annotations

from app.models.panels_models import Panel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def read_created_panel(
    db: AsyncSession, *, panel_id: int, global_id: int
):
    stmt = select(
        Panel.id,
        Panel.public_id,
        Panel.activated_at,
        Panel.expires_at,
    ).where(Panel.id == panel_id)
    stmt = stmt.where(Panel.global_id == global_id)
    row = await db.execute(stmt)
    rec = row.first()
    return rec
