"""Collection evidence persistence. Callers own transaction boundaries."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vip_registry_models import VipNftOwner
from app.models.wallets_models import WalletBinding


async def try_collection_lock(db: AsyncSession) -> bool:
    result = await db.execute(text(
        "SELECT pg_try_advisory_xact_lock(hashtextextended('efhc.vip.collection', 0))"
    ))
    return bool(result.scalar_one())


async def current_rows(db: AsyncSession) -> dict[str, VipNftOwner]:
    result = await db.execute(select(VipNftOwner).where(
        VipNftOwner.source == "snapshot", VipNftOwner.superseded_at.is_(None),
    ))
    return {row.nft_address: row for row in result.scalars()}


async def transfer_rows(
    db: AsyncSession, *, from_time: datetime,
) -> dict[tuple[str, int], VipNftOwner]:
    result = await db.execute(select(VipNftOwner).where(
        VipNftOwner.source == "transfer", VipNftOwner.effective_at >= from_time,
    ))
    return {(row.nft_address, int(row.tx_lt)): row for row in result.scalars()}


async def supersede(db: AsyncSession, ids: list[int], observed_at: datetime) -> None:
    if ids:
        await db.execute(update(VipNftOwner).where(
            VipNftOwner.id.in_(ids), VipNftOwner.superseded_at.is_(None),
        ).values(superseded_at=observed_at))


async def stage_evidence(db: AsyncSession, rows: list[dict[str, Any]]) -> None:
    if rows:
        # Do not ignore uniqueness conflicts: a divergent replay must roll
        # back rather than advance observation progress.
        await db.execute(insert(VipNftOwner.__table__), rows)


async def current_direct_vip_global_ids(db: AsyncSession) -> set[int]:
    """Current observed candidates only; not proof of temporal coverage.

    OWNER: marketplace custody ends eligibility. Never join reported
    beneficial ownership or use a sale label as a substitute for owner_address.
    """
    result = await db.execute(
        select(WalletBinding.global_id)
        .select_from(VipNftOwner)
        .join(WalletBinding, WalletBinding.wallet_address == VipNftOwner.wallet_address)
        .where(
            VipNftOwner.source == "snapshot",
            VipNftOwner.superseded_at.is_(None),
            WalletBinding.is_active.is_(True),
            WalletBinding.proof_verified.is_(True),
        )
        .distinct()
    )
    return {int(global_id) for global_id in result.scalars()}
