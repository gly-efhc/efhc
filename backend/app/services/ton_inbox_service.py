# backend/app/services/ton_inbox_service.py
# =====================================================================
# Общий проход TON Inbox для планировщика и активности пользователя.
# Расчёты и зачисление выполняет Watcher.
# =====================================================================

from __future__ import annotations

import asyncio
import json
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.crud.payment_intents_crud import expire_shop_intents
from app.domain.ton_provider_schedule import (
    PERIOD_SEC,
    PHASE_SEC,
    Provider,
    ProviderScope,
    latest_due_slot,
)
from app.services import scheduler_maintenance_service as maintenance
from app.services import watcher_service as watcher
from app.services.admin.admin_notifications import AdminNotifier
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
settings = get_settings()
SCHEMA = getattr(settings, "DB_SCHEMA_CORE", "efhc_core")


def _env_int(attr: str, default: int) -> int:
    val = getattr(settings, attr, default)
    try:
        return int(val or default)
    except Exception:
        return int(default)


# ---------------------------------------------------------------------
# Параметры тика/защиты (значения по умолчанию безопасные)
# ---------------------------------------------------------------------
INTERVAL_SEC: int = _env_int("CHECK_TON_INBOX_INTERVAL_SEC", 600)
TASK_TIMEOUT_SEC: int = _env_int("CHECK_TON_INBOX_TIMEOUT_SEC", 900)

TON_POLL_LIMIT: int = _env_int("TON_WATCHER_POLL_LIMIT", 1000)
TON_RETRY_LIMIT: int = _env_int("TON_WATCHER_RETRY_LIMIT", 500)
ACTIVITY_COOLDOWN_SEC = 60
ACTIVITY_REPLAY_SECONDS = 7 * 24 * 3600

RECONCILE_EVERY_TICKS: int = _env_int("TON_RECONCILE_EVERY_TICKS", 6)
RECONCILE_HOURS: int = _env_int("TON_RECONCILE_HOURS", 24)

LOCK_KEY1: int = _env_int("TON_INBOX_ADVISORY_KEY1", 0xEF0C)
LOCK_KEY2: int = _env_int("TON_INBOX_ADVISORY_KEY2", 0x01)

_LOCAL_LOCK = asyncio.Lock()


async def _try_acquire_advisory_lock(db: AsyncSession) -> bool:
    # Transaction-scoped: releasing a SQLAlchemy pooled connection after
    # commit must not strand a PostgreSQL session-level advisory lock.
    row = await maintenance.try_ton_advisory_lock(
        db, LOCK_KEY1, LOCK_KEY2
    )
    return bool(row.scalar())


async def _release_advisory_lock(db: AsyncSession) -> None:
    # XACT advisory lock is released by COMMIT / ROLLBACK (or session
    # close).
    # Session-level pg_advisory_unlock is intentionally never called.
    return None


def _json_dump_safe(obj: Any) -> str:
    try:
        return json.dumps(
            obj,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    except Exception:
        return "{}"


async def _next_reconcile_tick(db: AsyncSession) -> tuple[int, bool]:
    """Persist the reconcile cadence across scheduler restarts."""
    key = "scheduler.ton_reconcile_tick_counter"
    result = await maintenance.increment_reconcile_counter(db, key)
    tick = int(result.scalar_one())
    every = max(1, int(RECONCILE_EVERY_TICKS))
    return tick, tick % every == 0


async def _record_reconcile_success(db: AsyncSession) -> None:
    """Persist the last successful full reconciliation timestamp."""
    await maintenance.record_reconcile_success(db)


async def _notify_watcher_alert(
    db: AsyncSession,
    *,
    status: str,
    error_text: str,
    stats: dict[str, int] | None = None,
) -> None:
    payload = {
        "task_name": "check_ton_inbox",
        "status": status,
        "error_text": error_text,
        "stats": stats or {},
    }
    with suppress(Exception):
        await AdminNotifier.notify_generic(
            db,
            event="WATCHER_ALERT",
            message=(
                "⚠️ Watcher check_ton_inbox завершился с ошибкой\n"
                f"Статус: <b>{status}</b>\n"
                f"Ошибка: <code>{error_text}</code>"
            ),
            payload_json=_json_dump_safe(payload),
            send_telegram=True,
        )


async def _insert_scheduler_log(
    db: AsyncSession,
    *,
    status: str,
    error_text: str | None,
    duration_sec: float,
    stats: dict[str, int],
) -> None:
    (
        'Audit one shared check using the deployed Genesis PostgreSQL '
        'schema.\n\n    A failed SQL statement cannot be suppressed '
        'inside a PostgreSQL\n    transaction: it leaves the '
        'transaction aborted and may silently discard\n    the '
        'preceding activity watermark and financial watcher work.\n    '
    )
    await maintenance.insert_ton_scheduler_log(
        db,
        {
            "status": status,
            "error_text": error_text,
            "dur": max(0, int(duration_sec + 0.5)),
            "payload": _json_dump_safe(stats),
        },
    )


@dataclass
class TickResult:
    stats: dict[str, int]
    duration_sec: float
    status: str
    error_text: str | None = None


async def run_tick(
    db: AsyncSession,
    *,
    do_reconcile: bool = False,
    scan_new: bool = True,
    shop_recovery_tick: int | None = None,
    queued_runtime: bool = False,
) -> TickResult:
    start = time.perf_counter()
    stats: dict[str, int] = {}
    try:
        incoming = {}
        if scan_new:
            incoming = await watcher.process_incoming_payments(
                db, limit=TON_POLL_LIMIT, since_utime=None
            )
        stats["new_ok"] = sum(
            v for k, v in incoming.items() if not k.startswith("error")
        )
        for k, v in incoming.items():
            kk = f"new_{k}"
            stats[kk] = stats.get(kk, 0) + int(v)

        recovery: dict[str, int] = {}
        if shop_recovery_tick is not None:
            from app.services.shop_submission_service import (
                recover_pending_shop_tail,
            )

            recovery = await recover_pending_shop_tail(
                shop_recovery_tick, **(
                    {'queued_runtime': True} if queued_runtime else {}
                )
            )
            stats.update({
                f"shop_tail_{key}": int(value)
                for key, value in recovery.items()
            })

        retry = {}
        if not queued_runtime:
            retry = await watcher.reprocess_unfinished_logs(
                db, limit=TON_RETRY_LIMIT,
            )
        stats["retry_ok"] = sum(
            v for k, v in retry.items() if not k.startswith("error")
        )
        for k, v in retry.items():
            kk = f"retry_{k}"
            stats[kk] = stats.get(kk, 0) + int(v)

        reconciled: dict[str, int] = {}
        if do_reconcile and not queued_runtime:
            reconciled = await watcher.reconcile_last_hours(
                db,
                hours=RECONCILE_HOURS,
                limit=TON_POLL_LIMIT,
            )
            stats["reconcile_ok"] = sum(
                v
                for k, v in reconciled.items()
                if not k.startswith("error")
            )
            for k, v in reconciled.items():
                kk = f"reconcile_{k}"
                stats[kk] = stats.get(kk, 0) + int(v)
            if watcher.watcher_retry_error(reconciled) is None:
                await _record_reconcile_success(db)

        stats["expired_shop_intents"] = await expire_shop_intents(db)
        error_text = watcher.watcher_retry_error(
            incoming, retry, reconciled, recovery
        )
        status = "error" if error_text else "ok"
        dur = time.perf_counter() - start
        await _insert_scheduler_log(
            db,
            status=status,
            error_text=error_text,
            duration_sec=dur,
            stats=stats,
        )
        return TickResult(
            stats=stats,
            duration_sec=dur,
            status=status,
            error_text=error_text,
        )

    except asyncio.CancelledError:
        logger.info("check_ton_inbox: tick cancelled")
        raise

    except Exception:
        logger.exception("check_ton_inbox: tick failed")
        raise


async def _activity_last_success(db: AsyncSession) -> datetime | None:
    (
        'Persistent throttle across Render replicas and process '
        'restarts.'
    )
    value = (
        await maintenance.read_ton_activity_last_success(db)
    ).scalar_one_or_none()
    if not value:
        return None
    try:
        last = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return last.replace(tzinfo=UTC) if last.tzinfo is None else last
    except ValueError:
        return None


async def _activity_record_success(db: AsyncSession) -> None:
    await maintenance.record_ton_activity_success(
        db, {"value": datetime.now(UTC).isoformat()}
    )


async def _run_activity_check(
    db: AsyncSession, *, provider: Provider
) -> dict[str, object]:
    (
        'One bounded on-demand watcher pass; all credits use canonical '
        'bank service.'
    )
    now = datetime.now(UTC)
    last = await _activity_last_success(db)
    if (
        last is not None
        and (now - last).total_seconds() < ACTIVITY_COOLDOWN_SEC
    ):
        return {"status": "skipped", "reason": "cooldown", "stats": {}}

    # Replay since the last successful check, with a one-day overlap.
    # First run replays seven days. Exact tx_hash settlement prevents
    # double credit.
    since = (
        max(0, int(last.timestamp()) - 86400)
        if last is not None
        else max(0, int(now.timestamp()) - ACTIVITY_REPLAY_SECONDS)
    )
    started = time.perf_counter()
    incoming = await watcher.process_incoming_payments(
        db,
        limit=TON_POLL_LIMIT,
        since_utime=since,
        provider_only=provider,
    )
    if int(incoming.get("error_network", 0) or 0):
        raise RuntimeError("TON_ACTIVITY_UPSTREAM_UNAVAILABLE")
    # The scheduled maintenance job owns retries; a submission wakes one
    # SDK only.
    stats = {f"incoming_{k}": int(v) for k, v in incoming.items()}
    # Persist retryable outcomes for the next pass, but never advance
    # the
    # activity success watermark while any settlement is still
    # retryable.
    error_code = watcher.watcher_retry_error(incoming)
    status = "error" if error_code else "ok"
    if error_code is None:
        await _activity_record_success(db)
    await _insert_scheduler_log(
        db,
        status=status,
        error_text=error_code,
        duration_sec=time.perf_counter() - started,
        stats=stats,
    )
    await db.commit()
    result: dict[str, object] = {"status": status, "stats": stats}
    if error_code:
        result["error_code"] = error_code
    return result


async def _run_deposit_submission(
    db: AsyncSession, lock_db: AsyncSession
) -> dict[str, object]:
    (
        'Reuse both provider guards; scheduled jobs retain their '
        'independent phases.'
    )
    cfg = get_settings()
    if not cfg.TON_MAIN_WALLET:
        return {
            "status": "skipped",
            "reason": "wallet_unavailable",
            "stats": {},
        }
    scopes = [
        ProviderScope(
            cfg.TON_NETWORK, provider, cfg.TON_MAIN_WALLET, "native"
        )
        for provider in PHASE_SEC
    ]
    for scope in scopes:
        acquired = await maintenance.try_ton_advisory_lock(
            lock_db, *scope.advisory_keys
        )
        if not acquired.scalar_one():
            return {
                "status": "skipped",
                "reason": "provider_busy",
                "stats": {},
            }
    started = int(datetime.now(UTC).timestamp())
    if started % PHASE_SEC["toncenter"] == 0:
        return {
            "status": "skipped",
            "reason": "scheduled_due",
            "stats": {},
        }
    provider: Provider = (
        "toncenter"
        if started % PERIOD_SEC < PHASE_SEC["toncenter"]
        else "tonapi"
    )
    result = None
    try:
        result = await _run_activity_check(db, provider=provider)
        return result
    finally:
        # Use the existing dedicated lock transaction for dispatch
        # suppression.
        # Its commit publishes the skip markers and releases both guards
        # together.
        # A skipped admission is not an executed scan; never record
        # coverage here.
        if result is None or result.get("status") != "skipped":
            ended = int(datetime.now(UTC).timestamp())
            for scope in scopes:
                slot = latest_due_slot(scope.provider, ended)
                if slot is not None and started < slot <= ended:
                    await maintenance.claim_provider_dispatch(
                        lock_db, scope, slot
                    )
            await lock_db.commit()


async def run_once(
    *, activity_trigger: bool = False, scan_new: bool = True,
    queued_runtime: bool = False,
) -> dict[str, object]:
    (
        'One watcher pass; activity mode is user-triggered, bounded '
        'and throttled.'
    )
    if activity_trigger and _LOCAL_LOCK.locked():
        return {
            "status": "skipped",
            "reason": "local_lock_held",
            "stats": {},
        }
    # The canonical ledger commits each credited operation inside its
    # own
    # transaction. Hold the cross-replica XACT advisory lock on a
    # DIFFERENT
    # DB session; otherwise those bank commits release the lock
    # mid-scan.
    async with _LOCAL_LOCK, db_session() as lock_db, db_session() as db:
        got_lock = await _try_acquire_advisory_lock(lock_db)
        if not got_lock:
            return {
                "status": "skipped",
                "reason": "advisory_lock_held",
                "stats": {},
            }
        try:
            if activity_trigger:
                async with asyncio.timeout(TASK_TIMEOUT_SEC):
                    return await _run_deposit_submission(db, lock_db)
            tick_no, do_reconcile = await _next_reconcile_tick(db)
            async with asyncio.timeout(TASK_TIMEOUT_SEC):
                res = await run_tick(
                    db,
                    do_reconcile=do_reconcile,
                    scan_new=scan_new,
                    shop_recovery_tick=(
                        None if scan_new else tick_no
                    ),
                    **({'queued_runtime': True} if queued_runtime else {}),
                )
            await db.commit()
            return {
                "status": res.status,
                "duration_sec": res.duration_sec,
                "stats": res.stats,
                "error_text": res.error_text,
                "tick_no": tick_no,
                "reconcile": do_reconcile,
            }
        except TimeoutError:
            await db.rollback()
            logger.warning("check_ton_inbox: tick timeout")
            return {
                "status": "timeout_error",
                "error_code": "SCHEDULER_TIMEOUT",
                "stats": {},
            }
        except asyncio.CancelledError:
            await db.rollback()
            logger.info("check_ton_inbox: run_once cancelled")
            raise
        except Exception:
            await db.rollback()
            logger.exception("check_ton_inbox: run_once failed")
            return {
                "status": "error",
                "error_code": "SCHEDULER_INTERNAL_ERROR",
                "stats": {},
            }
        finally:
            # XACT lock is held until the dedicated session explicitly
            # ends.
            await lock_db.rollback()
            await _release_advisory_lock(lock_db)


async def run_scheduled_maintenance() -> dict[str, object]:
    (
        'Retry and reconcile under the legacy-compatible maintenance '
        'lock.\n\n    New transactions are collected by the two '
        'independently phased SDK jobs. Unresolved Shop orders also '
        'receive bounded exact evidence recovery.\n    '
    )
    return await run_once(scan_new=False, queued_runtime=True)
