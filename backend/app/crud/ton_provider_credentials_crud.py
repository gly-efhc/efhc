"""Persistence for encrypted TON credentials; never pass plaintext."""
from __future__ import annotations

from datetime import datetime
from typing import cast

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ton_provider_credentials_models import (
    TonProviderCredential,
)


async def storage_present(db: AsyncSession) -> bool:
    found = await db.execute(text(
        "SELECT to_regclass('efhc_core.ton_provider_credentials')"
    ))
    return found.scalar_one_or_none() is not None


async def read_credential(
    db: AsyncSession, provider: str,
) -> tuple[str, datetime] | None:
    result = await db.execute(
        select(
            TonProviderCredential.encrypted_api_key,
            TonProviderCredential.updated_at,
        ).where(TonProviderCredential.provider == provider)
    )
    row = result.one_or_none()
    if row is None:
        return None
    return str(row[0]), cast(datetime, row[1])


async def replace_credential(
    db: AsyncSession, provider: str, ciphertext: str,
) -> datetime:
    command = insert(TonProviderCredential).values(
        provider=provider, encrypted_api_key=ciphertext,
    )
    result = await db.execute(command.on_conflict_do_update(
        index_elements=[TonProviderCredential.provider],
        set_={
            "encrypted_api_key": command.excluded.encrypted_api_key,
            "updated_at": func.now(),
        },
    ).returning(TonProviderCredential.updated_at))
    return cast(datetime, result.scalar_one())


async def read_health(db: AsyncSession, provider: str) -> str | None:
    result = await db.execute(text(
        "SELECT value FROM efhc_core.app_settings WHERE key=:key"
    ), {"key": f"ton.credentials.health.{provider}"})
    return cast(str | None, result.scalar_one_or_none())


async def write_health(
    db: AsyncSession, provider: str, value: str,
) -> None:
    await db.execute(text(
        "INSERT INTO efhc_core.app_settings(key,value) "
        "VALUES(:key,:value) "
        "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, "
        "updated_at=NOW()"
    ), {"key": f"ton.credentials.health.{provider}", "value": value})


async def admit_health_slot(
    db: AsyncSession, provider: str, slot: int,
) -> bool:
    # Single durable claim; no repeated query for the same failed slot.
    result = await db.execute(text(
        "INSERT INTO efhc_core.app_settings(key,value) "
        "VALUES(:key,:slot) "
        "ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value, "
        "updated_at=NOW() WHERE app_settings.value::bigint < :number "
        "RETURNING key"
    ), {
        "key": f"ton.credentials.health.slot.{provider}",
        "slot": str(slot), "number": slot,
    })
    return result.scalar_one_or_none() is not None


async def lock_health(db: AsyncSession, provider: str) -> None:
    # Distinct lock from financial and runtime provider guards.
    await db.execute(text(
        "SELECT pg_advisory_xact_lock(198711, :provider)"
    ), {"provider": 1 if provider == "tonapi" else 2})
