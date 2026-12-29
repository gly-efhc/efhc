from __future__ import annotations

from app.models.identity_models import UserIdentity
from app.models.user_models import User
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def list_identities(
    db: AsyncSession, owner: int
) -> list[UserIdentity]:
    query = (
        select(UserIdentity)
        .where(
            UserIdentity.global_id == owner,
            UserIdentity.is_verified.is_(True),
            UserIdentity.status == "active",
        )
        .order_by(UserIdentity.is_primary.desc(), UserIdentity.id)
    )
    return list((await db.execute(query)).scalars().all())


async def get_user(
    db: AsyncSession, *, owner: int, lock: bool = False
) -> User | None:
    stmt = select(User).where(User.global_id == owner)
    if lock:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def lock_identity(
    db: AsyncSession, *, owner: int, identity_id: int
) -> UserIdentity | None:
    return await db.scalar(
        select(UserIdentity)
        .where(
            UserIdentity.id == identity_id,
            UserIdentity.global_id == owner,
            UserIdentity.status == "active",
            UserIdentity.is_verified.is_(True),
        )
        .with_for_update()
    )


def set_preference(user: User, *, key: str, value: dict) -> None:
    meta = dict(user.meta or {})
    meta[key] = value
    user.meta = meta
