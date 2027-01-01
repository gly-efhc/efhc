# backend/app/routes/admin_reports_routes.py
# =====================================================================
# Доменные административные отчёты для аналитики EFHC Bot.
#
# Канон:
# - только административные read-only GET endpoints;
# - никаких записей, idempotency creation или изменения балансов;
# - никаких synthetic/demo данных в runtime-ответах;
# - никаких персональных полей в payload отчёта;
# - только ограниченные реальные временные ряды из runtime truth tables.
# =====================================================================

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Annotated

from app.deps import AuthContext, get_db, require_admin
from app.schemas.admin.admin_domain_report_schemas import (
    AdminDomainReportOut,
    Bucket,
)
from app.schemas.admin.admin_economy_monthly_read_schemas import (
    AdminEconomyMonthlyOut,
    EconomyYearReport,
)
from app.schemas.admin.admin_economy_report_schemas import (
    AdminEconomyReportOut,
    EconomyPeriod,
)
from app.schemas.admin.admin_retention_preview_schemas import (
    AdminRetentionPreviewOut,
)
from app.services.admin import admin_domain_report_service as service
from app.services.admin import admin_economy_monthly_read_service
from app.services.admin.admin_economy_monthly_export import (
    MonthlyEconomyUnavailable,
    read_export_year,
)
from app.services.admin import (
    admin_economy_report_service as economy_service,
)
from app.services.admin import admin_retention_preview_service
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(
    prefix="/admin/reports",
    tags=["admin-reports"],
)


@router.get(
    "/users",
    response_model=AdminDomainReportOut,
    summary="Read-only user domain report",
)
async def reports_users(
    range_hours: Annotated[int, Query(ge=1, le=720)] = 24,
    bucket: Annotated[Bucket, Query()] = "hour",
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminDomainReportOut:
    return await service.read_users(
        db, range_hours=range_hours, bucket=bucket
    )


@router.get(
    "/bank",
    response_model=AdminDomainReportOut,
    summary="Read-only bank domain report",
)
async def reports_bank(
    range_hours: Annotated[int, Query(ge=1, le=720)] = 24,
    bucket: Annotated[Bucket, Query()] = "hour",
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminDomainReportOut:
    return await service.read_bank(
        db, range_hours=range_hours, bucket=bucket
    )


@router.get(
    "/panels",
    response_model=AdminDomainReportOut,
    summary="Read-only panels domain report",
)
async def reports_panels(
    range_hours: Annotated[int, Query(ge=1, le=2160)] = 168,
    bucket: Annotated[Bucket, Query()] = "day",
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminDomainReportOut:
    return await service.read_panels(
        db, range_hours=range_hours, bucket=bucket
    )


@router.get(
    "/withdrawals",
    response_model=AdminDomainReportOut,
    summary="Read-only withdrawals domain report",
)
async def reports_withdrawals(
    range_hours: Annotated[int, Query(ge=1, le=4320)] = 168,
    bucket: Annotated[Bucket, Query()] = "day",
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminDomainReportOut:
    # Preserve the existing hourly bound; extended ranges use UTC daily
    # buckets.
    if bucket == "hour" and range_hours > 720:
        raise HTTPException(
            status_code=422, detail="HOURLY_RANGE_LIMIT"
        )
    return await service.read_withdrawals(
        db, range_hours=range_hours, bucket=bucket
    )


@router.get(
    "/deposits",
    response_model=AdminDomainReportOut,
    summary="Read-only deposits domain report",
)
async def reports_deposits(
    range_hours: Annotated[int, Query(ge=1, le=720)] = 24,
    bucket: Annotated[Bucket, Query()] = "hour",
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminDomainReportOut:
    return await service.read_deposits(
        db, range_hours=range_hours, bucket=bucket
    )


@router.get(
    "/economy",
    response_model=AdminEconomyReportOut,
    summary="Read-only verified economic report",
)
async def reports_economy(
    period: Annotated[EconomyPeriod, Query()] = "all",
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminEconomyReportOut:
    return await economy_service.read_economy(db, period=period)


@router.get(
    "/economy/monthly",
    response_model=AdminEconomyMonthlyOut,
    response_model_exclude_unset=True,
    summary="Read-only immutable monthly economic history",
)
async def reports_economy_monthly(
    before: Annotated[date | None, Query()] = None,
    year: Annotated[int | None, Query(ge=2026, le=2029)] = None,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminEconomyMonthlyOut:
    if year is not None:
        if before is not None:
            raise HTTPException(422, detail="MONTH_CURSOR_INVALID")
        try:
            report = await read_export_year(
                db, year=year, now=datetime.now(UTC),
            )
        except MonthlyEconomyUnavailable as exc:
            raise HTTPException(409, detail=str(exc)) from exc
        return AdminEconomyMonthlyOut(
            months=[], next_before=None,
            year_report=EconomyYearReport.model_validate(
                asdict(report)
            ),
        )
    if before is not None and before.day != 1:
        raise HTTPException(
            status_code=422, detail="MONTH_CURSOR_INVALID"
        )
    return await admin_economy_monthly_read_service.read_months(
        db, before=before
    )


@router.get(
    "/retention-preview",
    response_model=AdminRetentionPreviewOut,
    summary="Read-only emergency financial history inventory",
)
async def reports_retention_preview(
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminRetentionPreviewOut:
    response.headers["Cache-Control"] = "private, no-store"
    return await admin_retention_preview_service.read_preview(db)
