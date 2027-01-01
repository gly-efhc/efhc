"""Short PostgreSQL transactions for provider-wide request admission."""
from __future__ import annotations

from app.domain.ton_provider_schedule import Provider
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def _key(provider: Provider) -> str:
    if provider not in ("tonapi", "toncenter"):
        raise ValueError("unknown provider")
    return f"ton.request.admission.{provider}"


async def try_lock(db: AsyncSession, provider: Provider) -> bool:
    _key(provider)
    result = await db.execute(text(
        "SELECT pg_try_advisory_xact_lock(198712, :provider)"
    ), {"provider": 1 if provider == "tonapi" else 2})
    return bool(result.scalar_one())


async def read_state(
    db: AsyncSession, provider: Provider
) -> tuple[int, str | None]:
    result = await db.execute(text(
        "SELECT floor(extract(epoch FROM clock_timestamp())*1000)::bigint, "
        "(SELECT value FROM efhc_core.app_settings WHERE key=:key)"
    ), {"key": _key(provider)})
    now, raw = result.one()
    return int(now), raw


async def write_state(
    db: AsyncSession, provider: Provider, value: str
) -> None:
    await db.execute(text(
        "INSERT INTO efhc_core.app_settings(key,value) VALUES(:key,:value) "
        "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()"
    ), {"key": _key(provider), "value": value})
