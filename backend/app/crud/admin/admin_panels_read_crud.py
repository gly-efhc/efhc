from __future__ import annotations

from typing import Any

from app.models.panels_models import Panel, panel_is_operational_clause
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def list_panels(
    db: AsyncSession,
    *,
    global_id: str | None,
    is_active: bool,
    limit: int,
    before_id: int | None,
    dead_only: bool = False,
):
    lifecycle = panel_is_operational_clause()
    stmt = (
        select(Panel)
        .where(~lifecycle if dead_only else lifecycle)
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


async def find_by_public_id(
    db: AsyncSession, *, panel_id: str
) -> Panel | None:
    return (
        await db.execute(
            select(Panel).where(Panel.public_id == panel_id)
        )
    ).scalar_one_or_none()


async def find_by_internal_id(
    db: AsyncSession, *, panel_id: int
) -> Panel | None:
    return await db.get(Panel, panel_id)


async def count_owner_panels(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            
                '\n            SELECT COUNT(1) AS cnt\n            '
                'FROM efhc_core.panels\n            WHERE global_id = '
                ':global_id\n              AND COALESCE(meta ->> '
                "'protectively_voided', 'false') <> 'true'"
            
        ),
        params,
    )


async def count_owner_active_panels(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n            SELECT COUNT(1) AS cnt\n            '
                'FROM efhc_core.panels\n            WHERE global_id = '
                ':global_id\n              AND is_active = TRUE\n      '
                '        AND expires_at > :now\n              AND '
                "COALESCE(meta ->> 'protectively_voided', 'false') <> "
                "'true'"
            
        ),
        params,
    )


async def lock_panel_owner_lifecycle(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT global_id
                  FROM efhc_core.users
                 WHERE global_id = :global_id
                 FOR UPDATE
                """
        ),
        params,
    )


async def read_panel_owner_exists(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT 1
            FROM efhc_core.users
            WHERE global_id = :global_id
            LIMIT 1"""
        ),
        params,
    )


async def read_panel_owner(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                        SELECT global_id
                          FROM efhc_core.panels
                         WHERE id = :panel_id
                        """
        ),
        params,
    )


async def read_panels_health_totals(db: AsyncSession):
    return await db.execute(
        text(
            
                '\n            SELECT\n                    COUNT(1) AS '
                'total_panels,\n                    SUM(CASE WHEN '
                'is_active THEN 1 ELSE 0 END)\n                      '
                'AS active_panels\n                FROM '
                'efhc_core.panels\n                WHERE COALESCE(meta '
                "->> 'protectively_voided', 'false') <> 'true'\n       "
                '         '
            
        )
    )


async def count_expired_panels(db: AsyncSession):
    return await db.execute(
        text(
            
                '\n            SELECT COUNT(1) AS expired_panels\n     '
                '           FROM efhc_core.panels\n                '
                'WHERE expires_at < NOW()\n                  AND '
                "COALESCE(meta ->> 'protectively_voided', 'false') <> "
                "'true'\n                "
            
        )
    )


async def count_last_generation_after_expiry(db: AsyncSession):
    return await db.execute(
        text(
            
                '\n            SELECT COUNT(1) AS cnt\n                '
                'FROM efhc_core.panels\n                WHERE '
                'last_generated_at IS NOT NULL\n                  AND '
                'expires_at IS NOT NULL\n                  AND '
                'last_generated_at > expires_at\n                  AND '
                "COALESCE(meta ->> 'protectively_voided', 'false') <> "
                "'true'\n                "
            
        )
    )


async def count_last_generation_in_future(db: AsyncSession):
    return await db.execute(
        text(
            
                '\n            SELECT COUNT(1) AS cnt\n                '
                'FROM efhc_core.panels\n                WHERE '
                'last_generated_at IS NOT NULL\n                  AND '
                'last_generated_at > NOW()\n                  AND '
                "COALESCE(meta ->> 'protectively_voided', 'false') <> "
                "'true'\n                "
            
        )
    )


async def count_expired_active_panels(db: AsyncSession):
    return await db.execute(
        text(
            
                '\n            SELECT COUNT(1) AS cnt\n                '
                'FROM efhc_core.panels\n                WHERE '
                'is_active = TRUE\n                  AND expires_at < '
                'NOW()\n                  AND COALESCE(meta ->> '
                "'protectively_voided', 'false') <> 'true'\n           "
                '     '
            
        )
    )


async def read_owner_panel_list(
    db: AsyncSession, include_expired: bool, params: dict[str, Any]
):
    return await db.execute(
        text(
            "\n".join(
                [
                    "SELECT",
                    "    id,",
                    "    global_id,",
                    "    is_active,",
                    "    activated_at,",
                    "    expires_at,",
                    "    archived_at,",
                    "    last_generated_at,",
                    "    COALESCE(generated_kwh, 0) AS generated_kwh",
                    "FROM efhc_core.panels",
                    (
                        'WHERE global_id = :global_id AND '
                        "COALESCE(meta ->> 'protectively_voided', "
                        "'false') <> 'true'"
                    )
                    + (
                        ""
                        if include_expired
                        else " AND is_active = TRUE"
                    ),
                    "ORDER BY id DESC",
                ]
            )
        ),
        params,
    )
