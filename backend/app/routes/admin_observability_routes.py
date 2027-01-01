# backend/app/routes/admin_observability_routes.py
# =====================================================================
# Контракты observability для реальных административных дашбордов EFHC
# Bot.
#
# Канон:
# - только административные read-only GET endpoints;
# - никаких write actions, создания idempotency или денежных мутаций;
# - никаких synthetic/demo/fake series в runtime;
# - никаких raw payload/meta, секретов или debug JSON наружу;
# - только ограниченные реальные временные ряды из runtime truth tables.
# =====================================================================

from __future__ import annotations

from typing import Annotated

from app.deps import AuthContext, get_db, require_admin
from app.schemas.admin.admin_observability_schemas import (
    AdminObservabilityEventsOut,
    AdminObservabilityHealthOut,
    AdminObservabilitySummaryOut,
    AdminObservabilityTimeseriesOut,
    Bucket,
    MetricName,
)
from app.schemas.admin.admin_storage_status_schemas import (
    AdminStorageStatusOut,
)
from app.services.admin import admin_observability_service as service
from app.services.admin import admin_storage_status_service
from app.services.admin import admin_runtime_diagnostics_service as diag
from app.schemas.admin.admin_runtime_diagnostics_schemas import (
    DatabaseRuntimeOut,
    RuntimeResourcesOut,
    RuntimeServicesOut,
)
from fastapi import APIRouter, Depends, Query, Response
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
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminObservabilitySummaryOut:
    return await service.read_summary(db)


@router.get(
    "/timeseries",
    response_model=AdminObservabilityTimeseriesOut,
    summary="Read-only real time-series for dashboard panels",
)
async def admin_observability_timeseries(
    metric: Annotated[MetricName, Query()] = "efhc_transfer_count",
    bucket: Annotated[Bucket, Query()] = "hour",
    range_hours: Annotated[int, Query(ge=1, le=720)] = 24,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminObservabilityTimeseriesOut:
    return await service.read_timeseries(
        db, metric=metric, bucket=bucket, range_hours=range_hours
    )


@router.get(
    "/events",
    response_model=AdminObservabilityEventsOut,
    summary="Отключённый дублирующий поток observability events",
)
async def admin_observability_events(
    _limit: Annotated[int, Query(ge=1, le=100, alias="limit")] = 40,
    *,
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminObservabilityEventsOut:
    # ЗАГЛУШКА ЦИКЛА 1719.
    # Причина: этот endpoint повторял безопасную проекцию тех же записей
    # efhc_transfers_log, которые уже полноценно доступны через
    # /admin/logs/transfers и текущую страницу Admin Logs. Дублирование
    # создавало две конкурирующие ленты одного источника истины. Маршрут
    # сохраняется как compatibility boundary, чтобы внешние consumers
    # получили явный ответ об отключении вместо скрытого удаления API.
    # Возвращать чтение БД сюда запрещено без нового решения
    # пользователя.
    return AdminObservabilityEventsOut()


@router.get(
    "/health",
    response_model=AdminObservabilityHealthOut,
    summary="Read-only observability contract health",
)
async def admin_observability_health(
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminObservabilityHealthOut:
    return await service.read_health()


@router.get(
    "/storage",
    response_model=AdminStorageStatusOut,
    summary="Read-only database and storage status",
)
async def admin_observability_storage(
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminStorageStatusOut:
    response.headers["Cache-Control"] = "private, no-store"
    return await admin_storage_status_service.read_storage_status(db)


@router.get(
    "/runtime-resources",
    response_model=RuntimeResourcesOut,
)
async def admin_runtime_resources(
    response: Response,
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> RuntimeResourcesOut:
    response.headers["Cache-Control"] = "private, no-store"
    return await diag.read_runtime_resources()


@router.get(
    "/runtime-services",
    response_model=RuntimeServicesOut,
)
async def admin_runtime_services(
    response: Response,
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> RuntimeServicesOut:
    response.headers["Cache-Control"] = "private, no-store"
    return await diag.read_runtime_services()


@router.get(
    "/database-runtime",
    response_model=DatabaseRuntimeOut,
)
async def admin_database_runtime(
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> DatabaseRuntimeOut:
    response.headers["Cache-Control"] = "private, no-store"
    return await diag.read_database_runtime()
