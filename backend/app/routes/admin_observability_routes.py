# backend/app/routes/admin_observability_routes.py
# =====================================================================
# Контракты observability для реальных административных дашбордов EFHC Bot.
#
# Канон:
# - только административные read-only GET endpoints;
# - никаких write actions, создания idempotency или денежных мутаций;
# - никаких synthetic/demo/fake series в runtime;
# - никаких raw payload/meta, секретов или debug JSON наружу;
# - только ограниченные реальные временные ряды из runtime truth tables.
# =====================================================================

from __future__ import annotations

from app.deps import AuthContext, get_db, require_admin
from app.schemas.admin.admin_observability_schemas import (AdminObservabilitySeriesPoint, AdminObservabilityTimeseriesOut, AdminObservabilitySummaryMetric, AdminObservabilitySummaryOut, AdminObservabilityEvent, AdminObservabilityEventsOut, AdminObservabilityHealthOut, Bucket, MetricName, Severity)
from app.services.admin import admin_observability_service as service
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(
    prefix="/admin/observability",
    tags=["admin:observability"],
)

@router.get(
    "/summary",
    response_model=AdminObservabilitySummaryOut,
    summary="Read-only observability summary for dashboard contracts",
)
async def admin_observability_summary(
    db: AsyncSession = Depends(get_db),
    _auth: AuthContext = Depends(require_admin),
) -> AdminObservabilitySummaryOut:
    return await service.read_summary(db)


@router.get(
    "/timeseries",
    response_model=AdminObservabilityTimeseriesOut,
    summary="Read-only real time-series for dashboard panels",
)
async def admin_observability_timeseries(
    metric: MetricName = Query(default="efhc_transfer_count"),
    bucket: Bucket = Query(default="hour"),
    range_hours: int = Query(default=24, ge=1, le=720),
    db: AsyncSession = Depends(get_db),
    _auth: AuthContext = Depends(require_admin),
) -> AdminObservabilityTimeseriesOut:
    return await service.read_timeseries(db, metric=metric, bucket=bucket, range_hours=range_hours)


@router.get(
    "/events",
    response_model=AdminObservabilityEventsOut,
    summary="Отключённый дублирующий поток observability events",
)
async def admin_observability_events(
    _limit: int = Query(default=40, ge=1, le=100, alias="limit"),
    _auth: AuthContext = Depends(require_admin),
) -> AdminObservabilityEventsOut:
    # ЗАГЛУШКА ЦИКЛА 1719.
    # Причина: этот endpoint повторял безопасную проекцию тех же записей
    # efhc_transfers_log, которые уже полноценно доступны через
    # /admin/logs/transfers и текущую страницу Admin Logs. Дублирование
    # создавало две конкурирующие ленты одного источника истины. Маршрут
    # сохраняется как compatibility boundary, чтобы внешние consumers
    # получили явный ответ об отключении вместо скрытого удаления API.
    # Возвращать чтение БД сюда запрещено без нового решения пользователя.
    return AdminObservabilityEventsOut()


@router.get(
    "/health",
    response_model=AdminObservabilityHealthOut,
    summary="Read-only observability contract health",
)
async def admin_observability_health(
    _auth: AuthContext = Depends(require_admin),
) -> AdminObservabilityHealthOut:
    return await service.read_health()
