from __future__ import annotations

from app.models.hub_links_models import HubLink
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def list_active_links(db: AsyncSession, *, code_prefix: str):
    stmt = (
        select(HubLink)
        .where(
            HubLink.code.like(f"{code_prefix}%"),
            HubLink.is_active.is_(True),
        )
        .order_by(HubLink.sort_order, HubLink.id)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return rows
