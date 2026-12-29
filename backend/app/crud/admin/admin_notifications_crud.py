from __future__ import annotations

from typing import Any

from app.core.sql_aliases_core import canon_schema
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def insert_notification(
    db: AsyncSession, schema: str, params: dict[str, Any]
):
    return await db.execute(
        text(
            "\n".join(
                [
                    "INSERT INTO "
                    + canon_schema(schema)
                    + ".admin_notifications",
                    "(event, payload_json, status, created_at)",
                    "VALUES (:e, :p, :s, NOW() AT TIME ZONE 'UTC')",
                    "RETURNING id",
                ]
            )
        ),
        params,
    )
