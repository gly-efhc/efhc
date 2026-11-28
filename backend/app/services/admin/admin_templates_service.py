from __future__ import annotations

from typing import Any

from app.crud.admin import admin_templates_crud as crud
from sqlalchemy.ext.asyncio import AsyncSession


async def get__all__templates(
    db: AsyncSession,
) -> list[dict[str, Any]]:
    rows = (
        (
            await crud.list_templates(db)
        )
        .scalars()
        .all()
    )
    return [
        {
            "key": row.key,
            "content": row.content,
            "description": row.description,
            "updated_at": row.updated_at,
        }
        for row in rows
    ]


async def update_template(
    db: AsyncSession,
    *,
    key: str,
    content: str | None,
) -> dict[str, Any] | None:
    row = await crud.get_template(db, key)
    if row is None:
        return None
    row.content = content if content not in {"", None} else None
    await db.commit()
    await crud.refresh_template(db, row)
    return {
        "key": row.key,
        "content": row.content,
        "description": row.description,
        "updated_at": row.updated_at,
    }
