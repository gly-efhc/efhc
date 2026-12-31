"""Persistence of the one global daily statistics control."""
from app.core.daily_report_control import SETTING_KEY
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_control_value(db: AsyncSession) -> str | None:
    result = await db.execute(
        text("SELECT value FROM efhc_core.app_settings WHERE key=:key"),
        {"key": SETTING_KEY},
    )
    value = result.scalar_one_or_none()
    return None if value is None else str(value)


async def lock_control(db: AsyncSession) -> None:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": SETTING_KEY},
    )


async def store_control_value(db: AsyncSession, value: str) -> None:
    await db.execute(
        text(
            "INSERT INTO efhc_core.app_settings (key,value) "
            "VALUES (:key,:value) ON CONFLICT (key) DO UPDATE "
            "SET value=EXCLUDED.value, updated_at=now()"
        ),
        {"key": SETTING_KEY, "value": value},
    )
