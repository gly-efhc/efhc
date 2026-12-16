"""Collection evidence persistence. Callers own transaction boundaries."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.vip_registry_models import VipNftOwner, VipWalletBindingHistory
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


async def capture_verified_binding(
    db: AsyncSession, *, global_id: int, wallet_id: int,
) -> bool:
    """Record a prospective verified binding in its existing transaction.

    Never infer an earlier interval from proof_verified_at or created_at.
    A repeated proof or primary change preserves an existing open interval.
    The binding row lock serializes capture with detach/reactivation.
    """
    wallet = (await db.execute(
        select(WalletBinding.wallet_address)
        .where(
            WalletBinding.id == wallet_id,
            WalletBinding.global_id == global_id,
            WalletBinding.is_active.is_(True),
            WalletBinding.proof_verified.is_(True),
        )
        .with_for_update()
    )).scalar_one_or_none()
    if wallet is None:
        raise ValueError("verified wallet binding required for history capture")
    prior = (await db.execute(
        select(VipWalletBindingHistory.global_id).where(
            VipWalletBindingHistory.wallet_address == wallet,
            VipWalletBindingHistory.eligible_until.is_(None),
        ).with_for_update()
    )).scalar_one_or_none()
    if prior is not None:
        if int(prior) != global_id:
            raise ValueError("open verified wallet history owner conflict")
        return False
    await db.execute(insert(VipWalletBindingHistory.__table__).values(
        global_id=global_id,
        wallet_address=wallet,
        eligible_from=func.clock_timestamp(),
    ))
    return True


async def close_ineligible_bindings(
    db: AsyncSession, *, global_id: int, wallet_address: str | None = None,
) -> None:
    """Close only open intervals whose verified active binding no longer exists.

    Called after a binding mutation, inside the same transaction. A remaining
    verified wallet is not closed; a concurrent new active binding is not
    mistaken for a removed one. The database statement clock gives one
    prospective boundary. No NFT/energy/ledger mutation occurs here.
    """
    history = VipWalletBindingHistory
    still_verified = select(WalletBinding.id).where(
        WalletBinding.global_id == history.global_id,
        WalletBinding.wallet_address == history.wallet_address,
        WalletBinding.is_active.is_(True),
        WalletBinding.proof_verified.is_(True),
    ).correlate(history).exists()
    stmt = update(history).where(
        history.global_id == global_id,
        history.eligible_until.is_(None),
        ~still_verified,
    )
    if wallet_address is not None:
        stmt = stmt.where(history.wallet_address == wallet_address)
    await db.execute(stmt.values(eligible_until=func.statement_timestamp()))
