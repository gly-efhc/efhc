from __future__ import annotations

from app.crud.panels_purchase_read_crud import read_created_panel
from sqlalchemy.ext.asyncio import AsyncSession


async def get_created_panel(
    db: AsyncSession, *, panel_id: int, global_id: int
):
    return await read_created_panel(
        db, panel_id=panel_id, global_id=global_id
    )
