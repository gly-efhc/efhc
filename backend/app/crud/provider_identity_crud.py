(
    'Provider identity and wallet persistence; callers own policy and '
    'transactions.'
)

from __future__ import annotations

from app.models.external_events_models import ProcessedExternalEvent
from app.models.identity_models import UserIdentity
from app.models.user_models import User
from app.models.wallets_models import WalletBinding
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession


async def lock_provider_identity(
    session: AsyncSession,
    *,
    provider: str,
    tenant: str,
    provider_subject: str,
) -> UserIdentity | None:
    statement = (
        select(UserIdentity)
        .where(
            UserIdentity.provider == provider,
            UserIdentity.provider_tenant == tenant,
            UserIdentity.provider_subject == provider_subject,
        )
        .with_for_update()
    )
    return await session.scalar(statement)


async def lock_wallet_binding(
    session: AsyncSession, *, provider_subject: str
) -> WalletBinding | None:
    statement = (
        select(WalletBinding)
        .where(WalletBinding.wallet_address == provider_subject)
        .with_for_update()
    )
    return await session.scalar(statement)


async def lock_account_user(
    session: AsyncSession, *, global_id: int
) -> User | None:
    statement = (
        select(User)
        .where(User.global_id == global_id)
        .with_for_update()
    )
    return await session.scalar(statement)


async def has_primary_identity(
    session: AsyncSession, *, global_id: int
) -> bool:
    statement = (
        select(UserIdentity.id)
        .where(
            UserIdentity.global_id == global_id,
            UserIdentity.is_primary.is_(True),
        )
        .limit(1)
    )
    return await session.scalar(statement) is not None


async def has_primary_binding(
    session: AsyncSession, *, global_id: int
) -> bool:
    statement = (
        select(WalletBinding.id)
        .where(
            WalletBinding.global_id == global_id,
            WalletBinding.is_primary.is_(True),
            WalletBinding.is_active.is_(True),
        )
        .limit(1)
    )
    return await session.scalar(statement) is not None


async def insert_wallet_binding(
    session: AsyncSession, *, binding: WalletBinding
):
    session.add(binding)
    await session.flush()


async def flush_wallet_binding(session: AsyncSession):
    await session.flush()


def add_provider_identity(
    session: AsyncSession, *, identity: UserIdentity
):
    session.add(identity)


async def insert_identity_and_binding(
    session: AsyncSession,
    *,
    identity: UserIdentity,
    binding: WalletBinding,
):
    session.add_all([identity, binding])
    await session.flush()


async def claim_provider_replay(
    session: AsyncSession, *, provider: str, replay_key: str
):
    statement = (
        postgresql_insert(ProcessedExternalEvent)
        .values(
            provider=provider,
            event_id=replay_key,
        )
        .on_conflict_do_nothing(
            constraint=(
                "uq_processed_external_events_provider_event_id"
            )
        )
        .returning(ProcessedExternalEvent.id)
    )
    return (await session.execute(statement)).scalar_one_or_none()


async def bind_provider_replay_owner(
    session: AsyncSession, *, event_id: int, global_id: int
):
    statement = (
        update(ProcessedExternalEvent)
        .where(
            ProcessedExternalEvent.id == int(event_id),
            or_(
                ProcessedExternalEvent.resolved_global_id.is_(None),
                ProcessedExternalEvent.resolved_global_id == global_id,
            ),
        )
        .values(resolved_global_id=global_id)
        .returning(ProcessedExternalEvent.id)
    )
    return (await session.execute(statement)).scalar_one_or_none()


async def read_verified_provider_global_ids(
    session: AsyncSession,
    *,
    provider: str,
    tenant: str,
    provider_subject: str,
):
    return list(
        (
            await session.scalars(
                select(UserIdentity.global_id)
                .where(
                    UserIdentity.provider == provider,
                    UserIdentity.provider_tenant == tenant,
                    UserIdentity.provider_subject == provider_subject,
                    UserIdentity.status == "active",
                    UserIdentity.is_verified.is_(True),
                    UserIdentity.verified_at.is_not(None),
                )
                .order_by(UserIdentity.id)
                .limit(2)
            )
        ).all()
    )


async def insert_provider_identity(
    session: AsyncSession, *, identity: UserIdentity
):
    session.add(identity)
    await session.flush()
