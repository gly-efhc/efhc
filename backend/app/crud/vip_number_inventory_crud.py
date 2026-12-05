"""Collection-level occupied VIP inventory. This stores no owner identifiers."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

PREFIX = "shop.vip_nft.occupied."


async def lock_number(db: AsyncSession, number: str) -> None:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": PREFIX + number},
    )


async def mark_occupied(db: AsyncSession, numbers: Sequence[str]) -> int:
    if not numbers:
        return 0
    for number in sorted(numbers):
        await lock_number(db, number)
    result = await db.execute(
        text("""
            INSERT INTO efhc_core.app_settings (key, value)
            SELECT unnest(CAST(:keys AS text[])), '1'
            ON CONFLICT (key) DO NOTHING
            RETURNING key
        """),
        {"keys": [PREFIX + number for number in numbers]},
    )
    return len(result.fetchall())


async def is_occupied(db: AsyncSession, number: str) -> bool:
    result = await db.execute(
        text("SELECT 1 FROM efhc_core.app_settings WHERE key = :key"),
        {"key": PREFIX + number},
    )
    return result.scalar_one_or_none() is not None


async def read_occupied(db: AsyncSession) -> set[str]:
    result = await db.execute(
        text("""
            SELECT substr(key, length(:prefix) + 1)
            FROM efhc_core.app_settings
            WHERE starts_with(key, :prefix)
        """),
        {"prefix": PREFIX},
    )
    return set(result.scalars())
