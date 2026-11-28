from __future__ import annotations

from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.system_templates_models import SystemTemplate
from sqlalchemy import select


async def list_templates(db: AsyncSession):
    return await db.execute(select(SystemTemplate).order_by(
                    SystemTemplate.key.asc()
                ))


async def get_template(db: AsyncSession, key: str):
    return await db.get(SystemTemplate, str(key))


async def refresh_template(db: AsyncSession, row: SystemTemplate):
    return await db.refresh(row)
