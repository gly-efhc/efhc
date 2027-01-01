# КАНОН: этот модуль намеренно не имеет prefix.
# system_routes: /health, /health/db, /health/runtime и близкие
# системные
# health endpoints живут без /system/ prefix по соглашению проекта.
# Не добавлять prefix без согласования с архитектором EFHC Bot.
# backend/app/routes/system_routes.py
# ======================================================================
# Назначение:
# Системные ручки EFHC Bot.
#
# Канон:
# - /cron/tick выполняет один проход и отдаёт JSON.
# - Без вечных циклов внутри HTTP.
# - Telegram webhook проверяет секрет.
# ======================================================================

from __future__ import annotations

import hmac
import json
import os
import re
import time
from pathlib import Path
from typing import Annotated, Any, cast

from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from app.core.runtime_observability import runtime_observability
from app.deps import (
    get_db,
    register_external_event_after_secret,
    require_admin_or_nft_or_key,
)
from app.lib.time import utcnow
from app.services import scheduler_background_health as background_health
from app.services import system_health_service as health_service
from app.services.scheduler_service import SchedulerService
from app.services.telegram_webhook_service import (
    TelegramWebhookUnavailable,
    process_verified_update,
)
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger("efhc.routes.system")
router = APIRouter(tags=["system"])


@router.get("/health")
async def health() -> dict[str, Any]:
    """Проверка живости сервиса."""
    return {"status": "ok"}


def _metrics_token_guard(value: str | None) -> None:
    settings = get_settings()
    env = str(getattr(settings, "env_normalized", "local") or "local")
    expected = str(os.getenv("METRICS_TOKEN", "") or "").strip()
    if env in {"prod", "stage", "staging"} and not expected:
        raise HTTPException(
            status_code=503,
            detail="Metrics access is not configured",
        )
    if expected and not hmac.compare_digest(value or "", expected):
        raise HTTPException(
            status_code=401,
            detail="Invalid metrics token",
        )


async def _detailed_health_guard(
    request: Request,
    db: AsyncSession,
) -> None:
    (
        'Разрешить detailed health только Admin session или metrics '
        'token.'
    )

    metrics_token = request.headers.get("X-Metrics-Token")
    if metrics_token is not None:
        _metrics_token_guard(metrics_token)
        return
    # Direct calls must honor the same application-scoped dependency
    # override
    # as Depends; isolated TEST preview does not change production RBAC.
    guard = request.app.dependency_overrides.get(
        require_admin_or_nft_or_key,
        require_admin_or_nft_or_key,
    )
    await guard(request, db)


@router.get("/meta/metrics", include_in_schema=False)
async def runtime_metrics(
    x_metrics_token: Annotated[
        str | None,
        Header(alias="X-Metrics-Token"),
    ] = None,
) -> dict[str, Any]:
    """Safe bounded HTTP metrics for monitoring collectors."""
    _metrics_token_guard(x_metrics_token)
    return cast(
        dict[str, Any],
        runtime_observability.snapshot(),
    )


@router.get("/meta/deployment", include_in_schema=False)
async def deployment_metadata(
    x_metrics_token: Annotated[
        str | None,
        Header(alias="X-Metrics-Token"),
    ] = None,
) -> dict[str, Any]:
    """Expose non-secret build provenance and deployment mode."""
    _metrics_token_guard(x_metrics_token)
    settings = get_settings()
    image_ref = str(os.getenv("IMAGE_REFERENCE", "") or "")
    image_digest = str(os.getenv("IMAGE_DIGEST", "") or "")
    immutable = bool(
        "@sha256:" in image_ref or image_digest.startswith("sha256:")
    )
    return {
        "ok": True,
        "environment": getattr(
            settings,
            "env_normalized",
            "local",
        ),
        "app_version": str(getattr(settings, "APP_VERSION", "unknown")),
        "build_sha": str(os.getenv("BUILD_SHA", "") or "unknown"),
        "image_immutable": immutable,
        "image_digest_present": bool(image_digest),
        "serverless": bool(getattr(settings, "SERVERLESS", False)),
        "scheduler_enabled": bool(
            getattr(settings, "SCHEDULER_ENABLED", False)
        ),
    }


@router.get("/health/readiness", response_model=None)
async def health_readiness(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, bool] | JSONResponse:
    """Coarse fail-closed readiness без internal runtime details."""

    settings = get_settings()
    try:
        await health_service.ping(db)
        version = await health_service.migration_version(db)
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False})

    migration_ok = str(version or "") == "0001"
    scheduler_enabled = bool(
        getattr(settings, "SCHEDULER_ENABLED", False)
    )
    if not scheduler_enabled:
        watcher_ok = True
    else:
        watcher_ok = False
        try:
            row = await health_service.watcher_latest(db)
        except Exception:
            row = None
        if row and row[1] is not None:
            age_sec = max(
                0.0, utcnow().timestamp() - row[1].timestamp()
            )
            watcher_ok = str(row[0] or "") == "ok" and age_sec <= 120

    metrics = runtime_observability.snapshot()
    critical_alert = any(
        item.get("severity") == "critical"
        for item in metrics.get("alerts", [])
    )
    ok = bool(migration_ok and watcher_ok and not critical_alert)
    if not ok:
        return JSONResponse(status_code=503, content={"ok": False})
    return {"ok": True}


@router.get("/health/db")
async def health_db(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    """Проверка БД и базовых инвариантов схемы.

    Возвращает компактный статус:
    - db.ok: выполнился SELECT 1
    - schema.ok: ключевые колонки withdraw_requests
    """
    out: dict[str, Any] = {
        "ok": False,
        "db": {"ok": False},
        "schema": {"ok": False},
    }

    try:
        await health_service.ping(db)
        out["db"]["ok"] = True
    except Exception:
        logger.exception(
            "health_db: database availability check failed"
        )
        out["db"]["error"] = "database_unavailable"
        return out

    try:
        schema = await _health_db_schema(db=db)
    except Exception:
        logger.exception("health_db: schema check failed")
        out["schema"] = {
            "ok": False,
            "status": "schema_check_unavailable",
        }
        return out
    out["schema"] = {
        "ok": bool(schema.get("ok")),
        "status": str(schema.get("status") or "unknown"),
    }
    out["ok"] = bool(out["db"]["ok"] and schema.get("ok"))
    return out


@router.get("/health/db-schema", response_model=None)
async def health_db_schema(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any] | JSONResponse:
    """Coarse DevOps schema-check с транспортной 503 при mismatch."""

    try:
        schema = await _health_db_schema(db=db)
    except Exception:
        logger.exception("health_db_schema: schema check failed")
        return JSONResponse(
            status_code=503,
            content={
                "ok": False,
                "status": "schema_check_unavailable",
            },
        )
    if not bool(schema.get("ok")):
        logger.error(
            "health_db_schema: mismatch: %s",
            schema,
        )
        return JSONResponse(
            status_code=503,
            content={"ok": False, "status": "schema_mismatch"},
        )
    return {"ok": True, "status": "ok"}


async def _health_db_schema(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict[str, Any]:
    """Проверка схемы БД по текущему канону.

    Если миграции не прогнаны до head, код может падать на
    отсутствующих колонках. Ручка даёт сигнал DevOps.

    Проверяем минимум: withdraw_requests содержит колонки для
    холда и рефанда.
    """
    schema = getattr(get_settings(), "DB_SCHEMA_CORE", "efhc_core")
    required_cols = {
        "id",
        "tg_id",
        "amount",
        "status",
        "idempotency_key",
        "hold_done",
        "refund_done",
        "payout_ref",
        "created_at",
        "updated_at",
    }

    cols = await health_service.withdraw_columns(db, schema=schema)
    missing = sorted(required_cols - cols)

    if missing:
        return {
            "ok": False,
            "status": "schema_mismatch",
            "schema": schema,
            "table": f"{schema}.withdraw_requests",
            "missing": missing,
            "hint": "Run migrations: alembic upgrade head",
        }

    return {"ok": True, "status": "ok", "schema": schema}


def _packaged_version() -> str:
    """Read the version baked from the signed package root into this image."""
    path = Path(__file__).resolve().parents[2] / "EFHC_PACKAGE_VERSION"
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""


def _packaged_series() -> str | None:
    path = Path(__file__).resolve().parents[2] / "EFHC_PACKAGE_SERIES"
    try:
        raw = path.read_bytes().decode("ascii")
    except (OSError, UnicodeError):
        return None
    value = raw.rstrip("\n")
    return value if raw == value + "\n" and value != "0000" and re.fullmatch(r"0[0-9]{3}", value) else None


def installed_build_metadata() -> dict[str, str | None]:
    """Identify the running package, not the frontend or pending release."""
    settings = get_settings()
    demo = os.getenv("EFHC_DEMO_ENABLED", "").strip().lower() in {
        "1", "true", "yes", "on",
    }
    raw_version = _packaged_version()
    source = (
        os.getenv("RENDER_GIT_COMMIT", "") if demo
        else os.getenv("BUILD_SHA", "")
    ).strip()
    revision = source if re.fullmatch(r"[0-9a-f]{40}", source) else None
    sfx = (
        not demo
        and getattr(settings, "env_normalized", "") == "prod"
        and raw_version != "0.0.0"
        and re.fullmatch(
            r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})"
            r"\.(0|[1-9][0-9]{0,5})", raw_version,
        )
    )
    return {
        "mode": "test" if demo else "sfx" if sfx else "unknown",
        "version": raw_version if sfx else None,
        "series": _packaged_series() if sfx else None,
        "revision": revision,
    }


@router.get("/health/runtime")
async def health_runtime(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    history_hours: int | None = None,
) -> dict[str, Any]:
    """Detailed runtime health под Admin/metrics authorization."""
    await _detailed_health_guard(request, db)
    if history_hours not in (None, 24, 168, 720):
        raise HTTPException(status_code=422, detail="Invalid history")
    out: dict[str, Any] = {
        "ok": False,
        "backend": {"ok": True},
        "installed_build": installed_build_metadata(),
        "db": {"ok": False},
        "background": background_health.unknown_background(),
        "network_collection": background_health.unknown_network(),
        "watcher": {
            "ok": False,
            "task_name": "check_ton_inbox",
            "last_heartbeat": None,
            "heartbeat_age_sec": None,
            "stale_after_sec": 120,
        },
    }

    try:
        await health_service.ping(db)
        out["db"]["ok"] = True
    except Exception:
        logger.exception(
            "health_runtime: database availability check failed"
        )
        out["db"]["error"] = "database_unavailable"
        return out

    # Optional diagnostics must not change the existing watcher/readiness
    # result or hide its failure. Savepoints preserve the read transaction.
    try:
        async with db.begin_nested():
            out["background"] = await background_health.read_background(
                db, history_hours=history_hours
            )
    except Exception as exc:
        logger.warning(
            "health_runtime: background evidence unavailable: %s",
            type(exc).__name__,
        )
    try:
        async with db.begin_nested():
            out["network_collection"] = await background_health.read_network(db)
    except Exception as exc:
        logger.warning(
            "health_runtime: network evidence unavailable: %s",
            type(exc).__name__,
        )

    try:
        row = await health_service.watcher_latest(db)
    except Exception:
        logger.exception("health_runtime: watcher query failed")
        out["watcher"]["error"] = "watcher_unavailable"
        out["ok"] = bool(out["db"]["ok"])
        return out

    if row is None:
        out["watcher"]["status"] = "missing"
        out["ok"] = bool(out["db"]["ok"])
        return out

    status = str(row[0] or "")
    executed_at = row[1]
    out["watcher"]["status"] = status
    if executed_at is not None:
        ts = executed_at.isoformat()
        age_sec = max(
            0.0, utcnow().timestamp() - executed_at.timestamp()
        )
        out["watcher"]["last_heartbeat"] = ts
        out["watcher"]["heartbeat_age_sec"] = round(age_sec, 2)
        out["watcher"]["ok"] = age_sec <= 120.0 and status == "ok"
    out["ok"] = bool(out["db"]["ok"] and out["watcher"]["ok"])
    return out


@router.get("/cron/tick", include_in_schema=False)
async def cron_tick(
    x_cron_secret: Annotated[
        str | None,
        Header(alias="X-Cron-Secret"),
    ] = None,
) -> dict[str, Any]:
    """Один проход планировщика.

    Рекомендуется внешний Cron каждые 5 минут.

    Безопасность:
    - в prod/stage CRON_SECRET обязателен и проверяется fail-closed;
    - в local/dev/ci пустой secret допускается только для разработки.
    """
    s = get_settings()
    env = getattr(s, "env_normalized", "local")
    cron_secret = str(getattr(s, "CRON_SECRET", "") or "").strip()
    if env in {"prod", "stage"} and not cron_secret:
        raise HTTPException(
            status_code=401,
            detail="Invalid cron secret",
        )
    if cron_secret:
        token = x_cron_secret or ""
        if not hmac.compare_digest(token, cron_secret):
            raise HTTPException(
                status_code=401,
                detail="Invalid cron secret",
            )

    t0 = time.perf_counter()
    sched = SchedulerService(publish_background=env in {"prod", "stage"})
    sched.register_defaults(strict=env in {"prod", "stage"})
    stats = await sched.run_single_tick()
    stats["total_wall_ms"] = round(
        (time.perf_counter() - t0) * 1000.0,
        2,
    )
    return dict(stats)


@router.post("/tg/webhook", include_in_schema=False)
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: Annotated[
        str | None,
        Header(alias="X-Telegram-Bot-Api-Secret-Token"),
    ] = None,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    x_event_id: Annotated[
        str | None,
        Header(alias="X-Event-Id"),
    ] = None,
    x_delivery_id: Annotated[
        str | None,
        Header(alias="X-Delivery-Id"),
    ] = None,
    x_update_id: Annotated[
        str | None,
        Header(alias="X-Telegram-Update-Id"),
    ] = None,
) -> dict[str, Any]:
    """Единая ручка Telegram Webhook.

    Канон:
    - вебхук попадает в aiogram.Dispatcher.

    Безопасность:
    - проверяем TELEGRAM_WEBHOOK_SECRET.
    """
    s = get_settings()
    webhook_secret = str(s.TELEGRAM_WEBHOOK_SECRET or "").strip()
    if s.env_normalized in {"prod", "stage"} and not webhook_secret:
        raise HTTPException(
            status_code=503,
            detail="Telegram webhook secret не настроен",
        )
    if webhook_secret:
        token = x_telegram_bot_api_secret_token or ""
        if not hmac.compare_digest(token, webhook_secret):
            raise HTTPException(
                status_code=401,
                detail="Неверный Telegram webhook secret",
            )

    raw = await request.body()
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=400,
            detail="INVALID_TELEGRAM_UPDATE",
        ) from exc
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=400,
            detail="INVALID_TELEGRAM_UPDATE",
        )

    async def register_event():
        return await register_external_event_after_secret(
            "telegram",
            request,
            db,
            x_event_id=x_event_id,
            x_delivery_id=x_delivery_id,
            x_update_id=x_update_id,
        )

    try:
        return await process_verified_update(
            db, payload=payload, register_event=register_event
        )
    except TelegramWebhookUnavailable as exc:
        raise HTTPException(
            status_code=503, detail="WEBHOOK_DEDUPE_UNAVAILABLE"
        ) from exc


__all__ = ["router"]
