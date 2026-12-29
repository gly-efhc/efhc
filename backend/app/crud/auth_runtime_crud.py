(
    'Auth storage primitives; root transaction and security policy '
    'remain in Identity.'
)

from __future__ import annotations

import uuid
from datetime import datetime

from app.identity.auth_runtime_storage_contract import (
    AuthSessionStatus,
    UserRoleStatus,
)
from app.identity.user_identities_storage_contract import (
    UserIdentityStatus,
)
from app.models.auth_models import AuthChallenge, AuthSession, UserRole
from app.models.identity_models import UserIdentity
from app.models.user_models import User
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.ext.asyncio import AsyncSession


async def lock_challenge_issuance(
    session: AsyncSession, *, lock_key: str
):
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:lock_key))"),
        {"lock_key": lock_key},
    )


async def cleanup_challenges(
    session: AsyncSession, *, now: datetime, cleanup_batch: int
):
    stale_ids = (
        select(AuthChallenge.id)
        .where(
            or_(
                AuthChallenge.expires_at <= now,
                AuthChallenge.consumed_at.is_not(None),
                AuthChallenge.invalidated_at.is_not(None),
            )
        )
        .order_by(AuthChallenge.expires_at.asc())
        .limit(cleanup_batch)
    )
    await session.execute(
        delete(AuthChallenge).where(AuthChallenge.id.in_(stale_ids))
    )


async def count_active_challenges(
    session: AsyncSession,
    *,
    provider: str,
    purpose_value: str,
    now: datetime,
):
    return int(
        (
            await session.scalar(
                select(func.count())
                .select_from(AuthChallenge)
                .where(
                    AuthChallenge.provider == provider,
                    AuthChallenge.purpose == purpose_value,
                    AuthChallenge.consumed_at.is_(None),
                    AuthChallenge.invalidated_at.is_(None),
                    AuthChallenge.expires_at > now,
                )
            )
        )
        or 0
    )


async def count_recent_challenges(
    session: AsyncSession,
    *,
    provider: str,
    purpose_value: str,
    window_start: datetime,
    issuance_fingerprint: str,
):
    return int(
        (
            await session.scalar(
                select(func.count())
                .select_from(AuthChallenge)
                .where(
                    AuthChallenge.provider == provider,
                    AuthChallenge.purpose == purpose_value,
                    AuthChallenge.created_at >= window_start,
                    AuthChallenge.challenge_metadata[
                        "issuance_fingerprint"
                    ].as_string()
                    == issuance_fingerprint,
                )
            )
        )
        or 0
    )


def add_challenge(session: AsyncSession, row: AuthChallenge):
    session.add(row)


async def consume_challenge(
    session: AsyncSession,
    *,
    token_hash: str,
    provider: str,
    tenant: str,
    purpose_value: str,
    domain_value: str,
    now: datetime,
    expected_challenge_id: uuid.UUID | None,
):
    predicates = [
        AuthChallenge.challenge_hash == token_hash,
        AuthChallenge.provider == provider,
        AuthChallenge.provider_tenant == tenant,
        AuthChallenge.purpose == purpose_value,
        AuthChallenge.domain == domain_value,
        AuthChallenge.consumed_at.is_(None),
        AuthChallenge.invalidated_at.is_(None),
        AuthChallenge.expires_at > now,
    ]
    if expected_challenge_id is not None:
        predicates.append(AuthChallenge.id == expected_challenge_id)

    statement = (
        update(AuthChallenge)
        .where(*predicates)
        .values(consumed_at=now)
        .returning(AuthChallenge.id)
    )
    return (await session.execute(statement)).scalar_one_or_none()


async def read_active_roles(session: AsyncSession, *, global_id: int):
    return (
        await session.execute(
            select(UserRole.role).where(
                UserRole.global_id == global_id,
                UserRole.status == UserRoleStatus.ACTIVE.value,
            )
        )
    ).scalars()


async def grant_role(
    session: AsyncSession,
    *,
    global_id: int,
    role_value: str,
    source_value: str,
    now: datetime,
):
    statement = (
        postgresql_insert(UserRole)
        .values(
            global_id=global_id,
            role=role_value,
            source=source_value,
            status=UserRoleStatus.ACTIVE.value,
            granted_at=now,
            revoked_at=None,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_update(
            constraint="uq_user_roles_global_id_role",
            set_={
                "source": source_value,
                "status": UserRoleStatus.ACTIVE.value,
                "granted_at": now,
                "revoked_at": None,
                "updated_at": now,
            },
        )
    )
    await session.execute(statement)


async def revoke_role(
    session: AsyncSession,
    *,
    global_id: int,
    role_value: str,
    now: datetime,
) -> bool:
    statement = (
        update(UserRole)
        .where(
            UserRole.global_id == global_id,
            UserRole.role == role_value,
            UserRole.status == UserRoleStatus.ACTIVE.value,
        )
        .values(
            status=UserRoleStatus.REVOKED.value,
            revoked_at=now,
            updated_at=now,
        )
        .returning(UserRole.id)
    )
    return (
        await session.execute(statement)
    ).scalar_one_or_none() is not None


async def lock_session_identity(
    session: AsyncSession, *, global_id: int, identity_id: int
):
    return (
        await session.execute(
            select(UserIdentity)
            .join(User, User.global_id == UserIdentity.global_id)
            .where(
                UserIdentity.id == identity_id,
                UserIdentity.global_id == global_id,
                UserIdentity.status == UserIdentityStatus.ACTIVE.value,
                UserIdentity.is_verified.is_(True),
                UserIdentity.verified_at.is_not(None),
                User.is_active.is_(True),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()


async def insert_session(
    session: AsyncSession,
    *,
    session_id: uuid.UUID,
    global_id: int,
    identity_id: int,
    token_hash: str,
    expires_at: datetime,
    now: datetime,
):
    session.add(
        AuthSession(
            id=session_id,
            global_id=global_id,
            identity_id=identity_id,
            token_hash=token_hash,
            status=AuthSessionStatus.ACTIVE.value,
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
    )
    await session.flush()


async def read_active_session(
    session: AsyncSession, *, token_hash: str, now: datetime
):
    return (
        await session.execute(
            select(AuthSession, UserIdentity)
            .join(
                UserIdentity,
                (UserIdentity.id == AuthSession.identity_id)
                & (UserIdentity.global_id == AuthSession.global_id),
            )
            .join(User, User.global_id == AuthSession.global_id)
            .where(
                AuthSession.token_hash == token_hash,
                AuthSession.status == AuthSessionStatus.ACTIVE.value,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
                UserIdentity.status == UserIdentityStatus.ACTIVE.value,
                UserIdentity.is_verified.is_(True),
                UserIdentity.verified_at.is_not(None),
                User.is_active.is_(True),
            )
        )
    ).one_or_none()


async def read_active_shop_source(
    session: AsyncSession,
    *,
    global_id: int,
    session_id: uuid.UUID,
    provider: str,
    now: datetime,
) -> datetime | None:
    (
        'A Shop capability cannot outlive its verified native source '
        'session.'
    )
    return (
        await session.execute(
            select(AuthSession.expires_at)
            .join(
                UserIdentity,
                (UserIdentity.id == AuthSession.identity_id)
                & (UserIdentity.global_id == AuthSession.global_id),
            )
            .join(User, User.global_id == AuthSession.global_id)
            .where(
                AuthSession.id == session_id,
                AuthSession.global_id == global_id,
                AuthSession.status == AuthSessionStatus.ACTIVE.value,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
                UserIdentity.provider == provider,
                UserIdentity.status == UserIdentityStatus.ACTIVE.value,
                UserIdentity.is_verified.is_(True),
                UserIdentity.verified_at.is_not(None),
                User.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()


async def revoke_session(
    session: AsyncSession, *, token_hash: str, now: datetime
) -> bool:
    statement = (
        update(AuthSession)
        .where(
            AuthSession.token_hash == token_hash,
            AuthSession.status == AuthSessionStatus.ACTIVE.value,
        )
        .values(
            status=AuthSessionStatus.REVOKED.value,
            revoked_at=now,
            updated_at=now,
        )
        .returning(AuthSession.id)
    )
    return (
        await session.execute(statement)
    ).scalar_one_or_none() is not None


async def record_user_app_visit(
    session: AsyncSession, *, global_id: int, now: datetime
):
    (
        'Monotonic server timestamp, scoped to the already '
        'authenticated account.'
    )
    await session.execute(
        update(User)
        .where(User.global_id == global_id, User.is_active.is_(True))
        .where(
            or_(User.last_seen_at.is_(None), User.last_seen_at < now)
        )
        .values(last_seen_at=now, updated_at=User.updated_at)
    )
