# backend/app/routes/user_routes.py
# ======================================================================
# EFHC Bot — пользовательские ручки.
# Профиль, балансы, подсказки для UI.
#
# Канон:
# - Только чтение. Денежные операции выполняют сервисы.
# - Все суммы наружу: Decimal с 8 знаками, округление вниз (d8).
# - Посекундные ставки генерации передаются фронту как источник истины.
# ======================================================================

from __future__ import annotations

from typing import Annotated

from app.core.logging_core import get_logger
from app.deps import d8, get_db
from app.identity.nonfinancial_owner import NonFinancialReadOwner
from app.identity.nonfinancial_read_dependency import (
    get_nonfinancial_read_owner,
)
from app.schemas.user_profile_api_schemas import (
    PanelsSummaryOut,
    UserProfileOut,
)
from app.services.panels_service import (
    panels_summary as svc_panels_summary,
)
from app.services.user_profile_service import read_user_profile
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
router = APIRouter(prefix="/user", tags=["user"])


async def get_user_profile(
    db: AsyncSession,
    *,
    global_id: int,
) -> UserProfileOut:
    profile = await read_user_profile(db, global_id=global_id)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Пользователь не найден.",
        )
    return profile


@router.get(
    "/me",
    response_model=UserProfileOut,
    summary="Профиль текущего пользователя",
)
async def get_me(
    db: Annotated[AsyncSession, Depends(get_db)],
    owner: Annotated[
        NonFinancialReadOwner, Depends(get_nonfinancial_read_owner)
    ],
) -> UserProfileOut:
    return await get_user_profile(db, global_id=owner.global_id)


@router.get(
    "/me/panels-summary",
    response_model=PanelsSummaryOut,
    summary="Сводка по панелям текущего пользователя",
)
async def get_my_panels_summary(
    db: Annotated[AsyncSession, Depends(get_db)],
    owner: Annotated[
        NonFinancialReadOwner, Depends(get_nonfinancial_read_owner)
    ],
) -> PanelsSummaryOut:
    try:
        s = await svc_panels_summary(db, global_id=owner.global_id)
    except Exception as exc:
        logger.warning(
            "panels_summary failed global_id=%s: %s",
            owner.global_id,
            exc,
        )
        raise HTTPException(
            status_code=500,
            detail="Временная ошибка. Повторите попытку.",
        ) from exc

    nearest = (
        s.nearest_expire_at.isoformat() if s.nearest_expire_at else None
    )
    return PanelsSummaryOut(
        active_count=int(s.active_count),
        total_generated_by_panels=format(
            d8(s.total_generated_by_panels), "f"
        ),
        nearest_expire_at=nearest,
    )
