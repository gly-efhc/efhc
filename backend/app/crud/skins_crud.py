from __future__ import annotations

from app.models.skins_models import UserCosmetics, UserSkin
from app.models.user_models import User
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def read_total_generated_kwh(db: AsyncSession, global_id: int):
    result = await db.execute(
        select(User.total_generated_kwh).where(
            User.global_id == global_id
        )
    )
    return result.scalar_one_or_none()


async def read_cosmetics(
    db: AsyncSession, global_id: int
) -> UserCosmetics | None:
    result = await db.execute(
        select(UserCosmetics).where(
            UserCosmetics.global_id == global_id
        )
    )
    return result.scalar_one_or_none()


def insert_cosmetics(
    db: AsyncSession, global_id: int, skin_id: int
) -> None:
    db.add(UserCosmetics(global_id=global_id, active_skin_id=skin_id))


def set_active_skin(row: UserCosmetics, skin_id: int) -> None:
    row.active_skin_id = skin_id


async def list_owned_skins(db: AsyncSession, global_id: int):
    result = await db.execute(
        select(UserSkin)
        .where(UserSkin.global_id == global_id)
        .order_by(UserSkin.skin_id.asc())
    )
    return result.scalars().all()


async def read_owned_skin(
    db: AsyncSession, global_id: int, skin_id: int
):
    result = await db.execute(
        select(UserSkin).where(
            UserSkin.global_id == global_id, UserSkin.skin_id == skin_id
        )
    )
    return result.scalar_one_or_none()


def insert_owned_skin(
    db: AsyncSession, global_id: int, skin_id: int
) -> None:
    db.add(UserSkin(global_id=global_id, skin_id=skin_id))
