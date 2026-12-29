from __future__ import annotations

from app.identity.user_identities_storage_contract import (
    UserIdentityStatus,
)
from app.models.identity_models import UserIdentity
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def read_verified_photo_identities(
    db: AsyncSession, *, global_id: int
):
    rows = (
        (
            await db.execute(
                select(UserIdentity)
                .where(
                    UserIdentity.global_id == global_id,
                    UserIdentity.status
                    == UserIdentityStatus.ACTIVE.value,
                    UserIdentity.is_verified.is_(True),
                )
                .order_by(
                    UserIdentity.is_primary.desc(),
                    UserIdentity.updated_at.desc(),
                    UserIdentity.id.desc(),
                )
            )
        )
        .scalars()
        .all()
    )

    return rows
