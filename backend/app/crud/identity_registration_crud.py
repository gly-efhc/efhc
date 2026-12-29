(
    'Database primitives for account registration and locked identity '
    'lookup.\n\nCaller owns validation, provider policy, and root '
    'transaction lifecycle.\n'
)

from __future__ import annotations

from datetime import UTC, datetime

from app.models.identity_models import UserIdentity
from app.models.referral_codes_models import ReferralCode
from app.models.referral_models import ReferralLink
from app.models.user_models import GLOBAL_ID_SEQUENCE, User
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def next_regular_global_id(session: AsyncSession):
    return await session.scalar(select(GLOBAL_ID_SEQUENCE.next_value()))


async def lock_referral_code(session: AsyncSession, *, code: str):
    return await session.scalar(
        select(ReferralCode)
        .where(ReferralCode.code == code)
        .with_for_update()
    )


async def lock_referral_user(session: AsyncSession, *, global_id: int):
    return await session.scalar(
        select(User)
        .where(User.global_id == global_id)
        .with_for_update()
    )


async def read_referral_provider_subject(
    session: AsyncSession,
    *,
    global_id: int,
    provider: str,
    tenant: str,
):
    return await session.scalar(
        select(UserIdentity.provider_subject)
        .where(
            UserIdentity.global_id == global_id,
            UserIdentity.provider == provider,
            UserIdentity.provider_tenant == tenant,
        )
        .limit(1)
    )


async def lock_existing_provider_identity(
    session: AsyncSession,
    *,
    provider: str,
    tenant: str,
    subject: str,
):
    return await session.scalar(
        select(UserIdentity.id)
        .where(
            UserIdentity.provider == provider,
            UserIdentity.provider_tenant == tenant,
            UserIdentity.provider_subject == subject,
        )
        .with_for_update()
    )


def add_new_user(
    session: AsyncSession, *, global_id: int, username: str | None
):
    # A newly registered account has no legacy financial checkpoints.
    # Enter temporal generation at creation, never the legacy mass path.
    user = User(
        global_id=global_id,
        username=username,
        meta={
            "temporal_energy_enabled": True,
            "temporal_cutover_at": datetime.now(UTC).isoformat(),
            "temporal_pre_anchor_vip_pending": False,
        },
    )
    session.add(user)
    return user


def add_referral_link(
    session: AsyncSession,
    *,
    inviter_global_id: int,
    invitee_global_id: int,
):
    session.add(
        ReferralLink(
            inviter_global_id=inviter_global_id,
            invitee_global_id=invitee_global_id,
        )
    )


async def flush_registration(session: AsyncSession):
    await session.flush()


async def lock_identity_key(session: AsyncSession, *, lock_key: int):
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": lock_key},
    )


async def lock_identity_candidates(
    session: AsyncSession,
    *,
    provider: str,
    tenant: str,
    subject: str,
):
    statement = (
        select(UserIdentity)
        .where(
            UserIdentity.provider == provider,
            UserIdentity.provider_tenant == tenant,
            UserIdentity.provider_subject == subject,
        )
        .order_by(UserIdentity.id)
        .limit(2)
        .with_for_update()
    )
    return list((await session.scalars(statement)).all())
