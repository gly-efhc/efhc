from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.utils_core import format_decimal_str
from app.crud.admin import admin_users_read_crud as crud
from app.crud.temporal_energy_projection import project_owner_generation
from app.deps import d8
from app.lib.time import utcnow
from app.schemas.admin.admin_users_api_schemas import (
    UserDetail,
    UserItem,
)
from app.schemas.ranks_schemas import RankAvatarOut
from app.services.rank_avatar_service import read_rank_avatars
from sqlalchemy.ext.asyncio import AsyncSession


def _iso(dt: Any) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        return dt
    if isinstance(dt, datetime):
        return dt.isoformat()
    return str(dt)


async def search_users(
    db: AsyncSession, *, q: str, limit: int
) -> list[UserItem]:
    rows = await crud.search_rows(db, q=q, limit=limit)
    out: list[UserItem] = []
    ids = [
        int(row.global_id)
        for row in rows
        if getattr(row, "temporal_enabled", False) is True
    ]
    projections = (
        await project_owner_generation(
            db, global_ids=ids, as_of=utcnow()
        )
        if ids
        else {}
    )
    for row in rows:
        projection = projections.get(int(row.global_id))
        out.append(
            UserItem(
                global_id=f"{int(row.global_id):010d}",
                username=row.username,
                is_active=bool(row.is_active),
                is_vip=bool(row.is_vip),
                ton_wallet=row.ton_wallet,
                main_balance=format_decimal_str(d8(row.main_balance)),
                bonus_balance=format_decimal_str(d8(row.bonus_balance)),
                available_kwh=format_decimal_str(
                    d8(
                        projection.available_kwh
                        if projection
                        else row.available_kwh
                    )
                ),
                total_generated_kwh=format_decimal_str(
                    d8(
                        projection.total_generated_kwh
                        if projection
                        else row.total_generated_kwh
                    )
                ),
                active_panels_count=int(row.active_panels_count or 0),
                last_seen_at=_iso(row.last_seen_at),
            )
        )
    return out


async def resolve_provider_ids(
    db: AsyncSession,
    *,
    subject: str,
    username: str,
    global_id_value: int | None,
) -> list[int]:
    return await crud.resolve_provider_rows(
        db,
        subject=subject,
        username=username,
        global_id_value=global_id_value,
    )


async def get_user_detail(
    db: AsyncSession, *, global_id: str
) -> UserDetail | None:
    row = await crud.get_detail_row(db, global_id=global_id)
    if not row:
        return None
    projection = None
    if getattr(row, "temporal_enabled", False) is True:
        projection = (
            await project_owner_generation(
                db, global_ids=[int(row.global_id)], as_of=utcnow()
            )
        )[int(row.global_id)]
    owner = int(row.global_id)
    avatars = await read_rank_avatars(db, [owner])
    return UserDetail(
        global_id=f"{int(row.global_id):010d}",
        username=row.username,
        is_active=bool(row.is_active),
        is_vip=bool(row.is_vip),
        ton_wallet=row.ton_wallet,
        main_balance=format_decimal_str(d8(row.main_balance)),
        bonus_balance=format_decimal_str(d8(row.bonus_balance)),
        available_kwh=format_decimal_str(
            d8(
                projection.available_kwh
                if projection
                else row.available_kwh
            )
        ),
        total_generated_kwh=format_decimal_str(
            d8(
                projection.total_generated_kwh
                if projection
                else row.total_generated_kwh
            )
        ),
        active_panels_count=int(row.active_panels_count or 0),
        last_seen_at=_iso(row.last_seen_at),
        last_sync_at=_iso(row.last_sync_at),
        created_at=_iso(row.created_at) or "",
        updated_at=_iso(row.updated_at) or "",
        vip_checked_at=_iso(row.vip_checked_at),
        vip_since=_iso(row.vip_since),
        avatar=avatars.get(owner, RankAvatarOut()),
        public_social_handles=getattr(
            row, "public_social_handles", None
        )
        or [],
    )
