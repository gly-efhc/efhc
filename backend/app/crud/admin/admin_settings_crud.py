from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession


async def get_row(
    db: AsyncSession, *, SCHEMA_ADMIN: str, norm_key: str
):
    sql = text(
        "\n".join(
            [
                "SELECT key, value, updated_at",
                "FROM " + SCHEMA_ADMIN + ".system_settings",
                "WHERE key = :k",
                "LIMIT 1",
            ]
        )
    )
    r: Result = await db.execute(sql, {"k": norm_key})
    row = r.fetchone()
    return row


async def mget_rows(
    db: AsyncSession, *, SCHEMA_ADMIN: str, norm_keys: list[str]
):
    sql = text(
        "\n".join(
            [
                "SELECT key, value, updated_at",
                "FROM " + SCHEMA_ADMIN + ".system_settings",
                "WHERE key = ANY(:keys)",
                "ORDER BY key ASC",
            ]
        )
    )
    r: Result = await db.execute(sql, {"keys": list(norm_keys)})
    rows = r.fetchall()

    return rows


async def set_row(
    db: AsyncSession, *, SCHEMA_ADMIN: str, norm_key: str, norm_val: str
):
    sql = text(
        "\n".join(
            [
                "INSERT INTO " + SCHEMA_ADMIN + ".system_settings",
                "(key, value, updated_at)",
                "VALUES (:k, :v, NOW() AT TIME ZONE 'UTC')",
                "ON CONFLICT (key) DO UPDATE",
                "SET value = EXCLUDED.value,",
                "updated_at = EXCLUDED.updated_at",
                "RETURNING key, value, updated_at",
            ]
        )
    )
    r: Result = await db.execute(sql, {"k": norm_key, "v": norm_val})
    row = r.fetchone()
    return row
