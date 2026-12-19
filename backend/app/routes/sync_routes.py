# backend/app/routes/sync_routes.py
# ======================================================================
# EFHC Bot — единый синхро-роут для фронта (сверка «на входе в экран»)
# ----------------------------------------------------------------------
# Назначение:
# • По запросу фронта (например, при открытии раздела) быстро «догоняет»
# посекундную генерацию конкретного пользователя (идемпотентно),
# затем возвращает единый снапшот для UI:
# - профиль и балансы,
# - сводку панелей,
# - предпросмотр обмена,
# - производную метрику gen_per_sec_effective (для анимации),
# - server_now и next_scheduler_eta_sec (когда тикнет планировщик).
#
# ИИ-защита / автономность:
# • Если догон генерации временно не удался (timeout/lock/network),
# мы НЕ роняем запрос — возвращаем актуальные на сейчас данные,
# параллельно ставим задачу в scheduler_task_log на авто-повтор
# ('resync_user_energy') и отдаём caller'у fallback_task_id.
# • Никаких денежных операций — только энергия (безопасно).
#
# Контракт:
# POST /sync/me?fresh=1
# fresh=1 — попытаться догнать генерацию перед сбором снапшота.
# Ответ: см. SyncSnapshotOut ниже.
# ======================================================================

from __future__ import annotations

import hashlib
from decimal import ROUND_DOWN, Decimal
from typing import Any

from app.domain.finance.efhc_amounts import EFHC_DECIMALS as EFHC_DECIMALS
from app.domain.finance.efhc_amounts import EFHC_QUANTUM as Q8
from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8
from app.deps import get_db
from app.identity.nonfinancial_owner import NonFinancialReadOwner
from app.identity.nonfinancial_read_dependency import (
    get_nonfinancial_read_owner,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.services.energy_service import (
    generate_energy_for_user as svc_generate_for_user,
)
from app.services.exchange_service import (
    preview_exchange as svc_preview_exchange,
)
from app.services.panels_service import (
    panels_summary as svc_panels_summary,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.encoders import jsonable_encoder
from app.schemas.sync_api_schemas import (
    ProfilePart,
    PanelsPart,
    ExchangePart,
    SyncMeta,
    SyncSnapshotOut,
)
from app.services.sync_snapshot_service import build_snapshot, SyncSnapshotError, _enqueue_resync_energy, _is_transient_error, _calc_next_tick_eta_sec
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

GEN_PER_SEC_BASE_KWH = get_rate_base_d8()
GEN_PER_SEC_VIP_KWH = get_rate_vip_d8()

TICK_SECONDS = 600  # плановый ритм планировщика 10 минут


def d8(x: Any) -> Decimal:
    """Привести Decimal к d8 с округлением вниз."""
    return Decimal(str(x)).quantize(Q8, rounding=ROUND_DOWN)


router = APIRouter(prefix="/sync", tags=["sync"])

# ----------------------------------------------------------------------
# Модели ответа
# ----------------------------------------------------------------------












# ----------------------------------------------------------------------
# Вспомогательные функции
# ----------------------------------------------------------------------


async def _build_sync_snapshot(
    *,
    global_id: int,
    request: Request,
    response: Response,
    fresh: bool,
    db: AsyncSession,
) -> SyncSnapshotOut | Response:
    """Собрать provider-neutral snapshot canonical account owner."""

    try:
        output = await build_snapshot(db, global_id=global_id, fresh=fresh)
    except SyncSnapshotError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    try:
        payload = jsonable_encoder(output)
        etag = hashlib.sha256(str(payload).encode("utf-8")).hexdigest()
        response.headers["ETag"] = etag
        if request.headers.get("If-None-Match") == etag:
            return Response(status_code=status.HTTP_304_NOT_MODIFIED)
    except Exception as exc:
        logger.warning(
            "sync: etag compute failed: %s",
            exc,
            exc_info=True,
        )
    return output


@router.post(
    "/me",
    response_model=SyncSnapshotOut,
    summary="Provider-neutral синхро-снапшот текущего account",
)
async def sync_current_owner_snapshot(
    request: Request,
    response: Response,
    fresh: bool = Query(
        True,
        description="Попытаться догнать генерацию перед snapshot",
    ),
    db: AsyncSession = Depends(get_db),
    owner: NonFinancialReadOwner = Depends(
        get_nonfinancial_read_owner
    ),
) -> SyncSnapshotOut | Response:
    """Собрать snapshot через canonical global_id auth owner."""

    output = await _build_sync_snapshot(
        global_id=int(owner.global_id),
        request=request,
        response=response,
        fresh=fresh,
        db=db,
    )
    # Only an ingress header explicitly configured as trusted is accepted.
    # This coarse hint is not used for authorization, telemetry or pricing.
    trusted_header = get_settings().ADS_TRUSTED_COUNTRY_HEADER.strip()
    if trusted_header and not isinstance(output, Response):
        country = request.headers.get(trusted_header, "").strip().upper()
        if len(country) == 2 and country.isascii() and country.isalpha() and country != "XX":
            response.headers["X-EFHC-Country-Hint"] = country
    return output
