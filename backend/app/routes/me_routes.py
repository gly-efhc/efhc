# КАНОН: этот модуль намеренно не имеет prefix.
# me_routes: маршруты /me смонтированы без /me-prefix; итоговые пути
# задаются include-слоем API router. Не добавлять prefix без
# согласования
# с архитектором EFHC Bot.
# backend/app/routes/me_routes.py
# =====================================================================
# GET /v1/me — локальный путь роутера.
# Финальный runtime путь задаётся через API_PREFIX.
# Безопасная витрина профиля для Telegram WebApp.
# • Идентификация: verified server-side auth session
# (initData/заголовки).
# • Денежных операций нет.
# • Если пользователя нет — маршрут завершается fail-closed; создание
#   допускается только через first-creation onboarding в /start.
# =====================================================================

from __future__ import annotations

from typing import Annotated

from app.deps import get_db
from app.identity.financial_owner import FinancialReadOwner
from app.identity.financial_read_dependency import (
    get_financial_read_owner,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.schemas.outcome_schemas import (
    OutcomeCommentSchema,
    OutcomePromoSchema,
    WithdrawOutcomeBundleSchema,
)
from app.services.outcome_service import get_withdraw_outcome_bundle
from app.services.user_profile_service import read_account_summary
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(tags=["me"])


@router.get("/v1/me")
async def me(
    db: Annotated[AsyncSession, Depends(get_db)],
    owner: Annotated[
        FinancialReadOwner, Depends(get_financial_read_owner)
    ],
) -> dict:
    summary = await read_account_summary(db, global_id=owner.global_id)
    if summary is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="user_not_onboarded",
        )
    return summary


@router.get(
    "/v1/me/withdraw-outcomes/{request_id}",
    response_model=WithdrawOutcomeBundleSchema,
)
async def me_withdraw_outcome(
    request_id: ApiLifetimeId,
    db: Annotated[AsyncSession, Depends(get_db)],
    owner: Annotated[
        FinancialReadOwner, Depends(get_financial_read_owner)
    ],
) -> WithdrawOutcomeBundleSchema:
    bundle = await get_withdraw_outcome_bundle(
        db,
        request_id=int(request_id),
        global_id=owner.global_id,
    )
    promo = None
    if bundle.promo is not None:
        promo = {
            "enabled": bundle.promo.enabled,
            "key": bundle.promo.key,
            "title": bundle.promo.title,
            "body": bundle.promo.body,
            "cta_label": bundle.promo.cta_label,
            "cta_url": bundle.promo.cta_url,
            "source": bundle.promo.source,
        }
    return WithdrawOutcomeBundleSchema(
        request_id=bundle.request_id,
        global_id=f"{int(bundle.global_id):010d}",
        outcome_kind=bundle.outcome_kind,
        locale=bundle.locale,
        comment=OutcomeCommentSchema.model_validate(
            {
                "text": bundle.comment.text,
                "template_key": bundle.comment.template_key,
                "source": bundle.comment.source,
                "locale": bundle.comment.locale,
                "manual_override_used": (
                    bundle.comment.manual_override_used
                ),
                "auto_translated": bundle.comment.auto_translated,
            }
        ),
        promo=OutcomePromoSchema.model_validate(promo)
        if promo is not None
        else None,
        top_zone_enabled=bool(bundle.promo),
        metadata=bundle.metadata,
    )
