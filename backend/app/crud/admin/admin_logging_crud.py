from __future__ import annotations

from typing import Any

from app.core.sql_aliases_core import canon_schema
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def insert_admin_log(
    db: AsyncSession, schema: str, params: dict[str, Any]
):
    return await db.execute(
        text(
            "\n".join(
                [
                    (
                        "INSERT INTO "
                        + canon_schema(schema)
                        + ".admin_action_log"
                    ),
                    "(admin_id, actor_global_id, action,",
                    " target_type, target_id, details_json, ip,",
                    " user_agent)",
                    "VALUES (:admin_id, :actor_global_id, :action,",
                    " :target_type, :target_id,",
                    " CAST(:details_json AS jsonb),",
                    " :ip,",
                    " :user_agent)",
                ]
            )
        ),
        params,
    )


async def read_admin_logs(
    db: AsyncSession,
    schema: str,
    where: list[str],
    order: str,
    params: dict[str, Any],
):
    allowed = {
        "1=1",
        "actor_global_id = :gid",
        "admin_id = :aid",
        "action = :act",
        "target_type = :tt",
    }
    if order not in {"ASC", "DESC"} or any(
        clause not in allowed for clause in where
    ):
        raise ValueError("Invalid admin log filter")
    return await db.execute(
        text(
            "\n".join(
                [
                    "SELECT id, actor_global_id, admin_id, action,",
                    " target_type,",
                    " target_id, details_json, ip, user_agent,",
                    " created_at",
                    "FROM "
                    + canon_schema(schema)
                    + ".admin_action_log",
                    f"WHERE {' AND '.join(where)}",
                    f"ORDER BY id {order}",
                    "LIMIT :limit OFFSET :offset",
                ]
            )
        ),
        params,
    )
