from __future__ import annotations

from app.models.ads_models import AdAdminAuditLog, AdProviderConfig
from sqlalchemy import select
from sqlalchemy.engine import Result
from sqlalchemy.ext.asyncio import AsyncSession


def add_audit_log(db: AsyncSession, row: AdAdminAuditLog) -> None:
    db.add(row)


async def read_provider_config(
    db: AsyncSession, code: str
) -> Result[AdProviderConfig]:
    return await db.execute(
        select(AdProviderConfig).where(AdProviderConfig.code == code)
    )


def add_provider_config(
    db: AsyncSession, row: AdProviderConfig
) -> None:
    db.add(row)
