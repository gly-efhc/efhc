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

from app.deps import AuthContext, get_db, require_admin
from app.schemas.admin.admin_domain_report_schemas import (AdminDomainReportTrendPoint, AdminBankPolicyOut, AdminDomainReportOut, Bucket, Domain)
from app.services.admin import admin_domain_report_service as service
from fastapi import APIRouter, Depends, HTTPException, Query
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
    range_hours: int = Query(default=24, ge=1, le=720),
    bucket: Bucket = Query(default="hour"),
    db: AsyncSession = Depends(get_db),
    _auth: AuthContext = Depends(require_admin),
) -> AdminDomainReportOut:
    return await service.read_users(db, range_hours=range_hours, bucket=bucket)


@router.get(
    "/bank",
    response_model=AdminDomainReportOut,
    summary="Read-only bank domain report",
)
async def reports_bank(
    range_hours: int = Query(default=24, ge=1, le=720),
    bucket: Bucket = Query(default="hour"),
    db: AsyncSession = Depends(get_db),
    _auth: AuthContext = Depends(require_admin),
) -> AdminDomainReportOut:
    return await service.read_bank(db, range_hours=range_hours, bucket=bucket)


@router.get(
    "/panels",
    response_model=AdminDomainReportOut,
    summary="Read-only panels domain report",
)
async def reports_panels(
    range_hours: int = Query(default=168, ge=1, le=2160),
    bucket: Bucket = Query(default="day"),
    db: AsyncSession = Depends(get_db),
    _auth: AuthContext = Depends(require_admin),
) -> AdminDomainReportOut:
    return await service.read_panels(db, range_hours=range_hours, bucket=bucket)


@router.get(
    "/withdrawals",
    response_model=AdminDomainReportOut,
    summary="Read-only withdrawals domain report",
)
async def reports_withdrawals(
    range_hours: int = Query(default=168, ge=1, le=4320),
    bucket: Bucket = Query(default="day"),
    db: AsyncSession = Depends(get_db),
    _auth: AuthContext = Depends(require_admin),
) -> AdminDomainReportOut:
    # Preserve the existing hourly bound; extended ranges use UTC daily buckets.
    if bucket == "hour" and range_hours > 720:
        raise HTTPException(status_code=422, detail="HOURLY_RANGE_LIMIT")
    return await service.read_withdrawals(db, range_hours=range_hours, bucket=bucket)


@router.get(
    "/deposits",
    response_model=AdminDomainReportOut,
    summary="Read-only deposits domain report",
)
async def reports_deposits(
    range_hours: int = Query(default=24, ge=1, le=720),
    bucket: Bucket = Query(default="hour"),
    db: AsyncSession = Depends(get_db),
    _auth: AuthContext = Depends(require_admin),
) -> AdminDomainReportOut:
    return await service.read_deposits(db, range_hours=range_hours, bucket=bucket)
