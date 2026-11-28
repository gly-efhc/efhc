from __future__ import annotations

from app.models.panels_models import Panel, panel_is_operational_clause
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def list_panels(db: AsyncSession, *, global_id: str | None, is_active: bool, limit: int, before_id: int | None):
    stmt = (
        select(Panel)
        .where(panel_is_operational_clause())
        .order_by(Panel.id.desc())
        .limit(int(limit) + 1)
    )

    if global_id is not None:
        stmt = stmt.where(Panel.global_id == int(global_id))
    if is_active:
        stmt = stmt.where(Panel.is_active.is_(True))
    if before_id is not None:
        stmt = stmt.where(Panel.id < before_id)
    res = await db.execute(stmt)
    rows = list(res.scalars().all())
    return rows


async def find_by_public_id(db: AsyncSession, *, panel_id: str) -> Panel | None:
    return (await db.execute(select(Panel).where(Panel.public_id == panel_id))).scalar_one_or_none()


async def find_by_internal_id(db: AsyncSession, *, panel_id: int) -> Panel | None:
    return await db.get(Panel, panel_id)
