"""Application read use cases for user profile and account summary."""
from __future__ import annotations

from datetime import timedelta

from app.core.logging_core import get_logger
from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8
from app.crud import user_crud
from app.deps import d8
from app.lib.time import utcnow
from app.schemas.user_profile_api_schemas import UserProfileOut
from app.services.nft_check_service import check_user_vip_once
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
GEN_PER_SEC_BASE_KWH = get_rate_base_d8()
GEN_PER_SEC_VIP_KWH = get_rate_vip_d8()


async def read_user_profile(db: AsyncSession, *, global_id: int) -> UserProfileOut | None:
    rec = await user_crud.read_user_profile_row(db, global_id=global_id)
    if not rec:
        return None
    return UserProfileOut(
        global_id=f"{int(rec[0]):010d}",
        username=(str(rec[1]) if rec[1] is not None else None),
        is_vip=bool(rec[2]),
        main_balance=format(d8(rec[3]), "f"),
        bonus_balance=format(d8(rec[4]), "f"),
        available_kwh=format(d8(rec[5]), "f"),
        total_generated_kwh=format(d8(rec[6]), "f"),
        gen_per_sec_base_kwh=format(d8(GEN_PER_SEC_BASE_KWH), "f"),
        gen_per_sec_vip_kwh=format(d8(GEN_PER_SEC_VIP_KWH), "f"),
    )


async def read_account_summary(db: AsyncSession, *, global_id: int) -> dict | None:
    user = await user_crud.get_user_by_global_id(db, global_id=global_id)
    if user is None:
        return None
    try:
        now = utcnow()
        last_checked = getattr(user, "vip_checked_at", None)
        stale = (last_checked is None) or (
            now - last_checked > timedelta(seconds=600)
        )
        if stale:
            await check_user_vip_once(
                db,
                global_id=int(user.global_id),
                force_refresh=False,
            )
            await db.commit()
            await user_crud.refresh_user_row(db, user)
    except Exception:
        logger.warning("me: vip refresh failed", exc_info=True)

    return {
        "global_id": (
            f"{int(user.global_id):010d}"
            if getattr(user, "global_id", None) is not None
            else None
        ),
        "username": user.username,
        "vip": bool(user.is_vip),
    }
