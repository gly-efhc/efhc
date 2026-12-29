"""Admin API центра управления рекламной инфраструктурой EFHC."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Never, cast

from app.deps import (
    AuthContext,
    get_db,
    require_admin,
    require_admin_write,
)
from app.identity.types import format_global_id, global_id_from_database
from app.integrations.ads.base import AdContext
from app.schemas.admin.admin_ads_schemas import (
    ProviderSaveIn,
    ProviderTestIn,
    RevenueOptimizerApplyIn,
    SecretDeleteIn,
    SecretReplaceIn,
)
from app.services.admin.admin_ads_service import (
    delete_secret,
    get_provider,
    list_providers,
    replace_secret,
    reset_provider_errors,
    save_provider,
    test_provider,
)
from app.services.ads.analytics_service import ads_dashboard
from app.services.ads.provider_reporting_service import (
    provider_report_dashboard,
)
from app.services.ads.revenue_optimizer import revenue_recommendation
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/admin/ads", tags=["admin:ads"])


def _error(exc: ValueError) -> Never:
    raise HTTPException(status_code=400, detail=str(exc)) from exc


def _admin_display(auth: AuthContext) -> str:
    return str(
        format_global_id(global_id_from_database(auth.global_id))
    )


def _test_context(request: Request) -> AdContext:
    return AdContext(
        app_language="en",
        country_code=None,
        platform="admin-test",
        user_agent=str(request.headers.get("user-agent") or "")[:1024]
        or None,
        ip_address=request.client.host if request.client else None,
        provider_tg_id=None,
        telegram_premium=None,
        test_mode=True,
    )


@router.get("/dashboard")
async def admin_ads_dashboard(
    period: str = "7d",
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    *,
    _auth: Annotated[AuthContext, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    (
        'Фактическая revenue/fill/completion telemetry рекламного '
        'контура.'
    )

    try:
        dashboard = await ads_dashboard(
            db,
            period=period,
            date_from=date_from,
            date_to=date_to,
        )
        dashboard["provider_reports"] = await provider_report_dashboard(
            db,
            period,
            datetime.fromisoformat(dashboard["from"]),
            datetime.fromisoformat(dashboard["to"]),
        )
        return dashboard
    except ValueError as exc:
        _error(exc)


@router.get("/revenue-optimizer")
async def admin_ads_revenue_optimizer(
    period: str = "30d",
    min_requests: int = 20,
    *,
    _auth: Annotated[AuthContext, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any],
            await revenue_recommendation(
                db, period=period, min_requests=min_requests
            ),
        )
    except ValueError as exc:
        _error(exc)


@router.post("/revenue-optimizer/apply")
async def admin_ads_apply_revenue_optimizer(
    body: RevenueOptimizerApplyIn,
    auth: Annotated[AuthContext, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    try:
        result = cast(
            dict[str, Any],
            await revenue_recommendation(
                db, period=body.period, min_requests=body.min_requests
            ),
        )
        order = list(result.get("recommended_order") or [])
        if not order:
            raise ValueError("INSUFFICIENT_REVENUE_DATA")
        # Admin-triggered priority changes идут через canonical Admin
        # service,
        # поэтому каждое изменение имеет audit row без секретных
        # значений.
        for priority, code in enumerate(order):
            await save_provider(
                db,
                code=str(code),
                admin_global_id=auth.global_id,
                priority=priority,
            )
        result["applied_by"] = _admin_display(auth)
        return result
    except ValueError as exc:
        _error(exc)


@router.get("/providers")
async def admin_ads_providers(
    _auth: Annotated[AuthContext, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[dict[str, Any]]:
    """Provider cards с masked secrets и runtime readiness."""

    try:
        return cast(list[dict[str, Any]], await list_providers(db))
    except ValueError as exc:
        _error(exc)


@router.get("/providers/{code}")
async def admin_ads_provider(
    code: str,
    _auth: Annotated[AuthContext, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    try:
        return cast(dict[str, Any], await get_provider(db, code))
    except (ValueError, KeyError) as exc:
        _error(ValueError(str(exc)))


@router.put("/providers/{code}")
async def admin_ads_save_provider(
    code: str,
    body: ProviderSaveIn,
    auth: Annotated[AuthContext, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any],
            await save_provider(
                db,
                code=code,
                admin_global_id=auth.global_id,
                **body.model_dump(exclude_none=True),
            ),
        )
    except (ValueError, KeyError) as exc:
        _error(ValueError(str(exc)))


@router.post("/providers/{code}/secrets/replace")
async def admin_ads_replace_secret(
    code: str,
    body: SecretReplaceIn,
    auth: Annotated[AuthContext, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any],
            await replace_secret(
                db,
                code=code,
                field_name=body.field,
                value=body.value,
                admin_global_id=auth.global_id,
            ),
        )
    except (ValueError, KeyError) as exc:
        _error(ValueError(str(exc)))


@router.post("/providers/{code}/secrets/delete")
async def admin_ads_delete_secret(
    code: str,
    body: SecretDeleteIn,
    auth: Annotated[AuthContext, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any],
            await delete_secret(
                db,
                code=code,
                field_name=body.field,
                admin_global_id=auth.global_id,
            ),
        )
    except (ValueError, KeyError) as exc:
        _error(ValueError(str(exc)))


@router.post("/providers/{code}/test")
async def admin_ads_test_provider(
    code: str,
    body: ProviderTestIn,
    request: Request,
    auth: Annotated[AuthContext, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    try:
        result = cast(
            dict[str, Any],
            await test_provider(
                db,
                code=code,
                admin_global_id=auth.global_id,
                context=_test_context(request),
                mode=body.mode,
            ),
        )
        result["admin_global_id"] = _admin_display(auth)
        return result
    except (ValueError, KeyError) as exc:
        _error(ValueError(str(exc)))


@router.post("/providers/{code}/reset-errors")
async def admin_ads_reset_errors(
    code: str,
    auth: Annotated[AuthContext, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    try:
        return cast(
            dict[str, Any],
            await reset_provider_errors(
                db,
                code=code,
                admin_global_id=auth.global_id,
            ),
        )
    except (ValueError, KeyError) as exc:
        _error(ValueError(str(exc)))
