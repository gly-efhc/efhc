# backend/app/services/scheduler_service.py
# ======================================================================
# Назначение кода:
# Централизованный планировщик фоновых задач EFHC Bot.
#
# Канон/инварианты:
# • Единый ритм: автоцикл каждые 10 минут (или иной INTERVAL_SEC).
# • Время — триггер пробуждения, НЕ фильтр данных.
# (обрабатываем «всё незавершённое», а не «за последние Х минут»).
# • Денежная логика вне планировщика.
#   Планировщик только вызывает run_once() у задач.
# у задач, а идемпотентность обеспечивается БД/сервисами.
#
# Serverless (Vercel) важное:
# • В Serverless НЕЛЬЗЯ запускать while True внутри HTTP-обработчика.
# • Поэтому у нас два режима:
# 1) VPS: start() запускает вечный цикл.
# 2) Serverless: /cron/tick вызывает run_single_tick() (один проход).
# • Предохранитель: при SERVERLESS=true вызов start() запрещён.
#
# ИИ-защита/самовосстановление:
# • Каждая задача выполняется с таймаутом.
# • Ошибки логируются и не роняют тик.
# • После ошибок применяется backoff (до BACKOFF_MAX_SEC).
# • Параллелизм ограничен MAX_PARALLEL_TASKS.
# ======================================================================

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

from app.core.async_tasks import create_logged_task
from app.core.logging_core import get_logger
from app.core.scheduler_background_health import (
    BackgroundRun,
    BackgroundSource,
    make_background_pass,
)
from app.core.scheduler_config import SchedulerSettings
from app.domain.ton_provider_schedule import (
    PASS_WARNING_SEC,
    PERIOD_SEC,
    PHASE_SEC,
    Provider,
    ProviderPassBudget,
    latest_due_slot,
)
from app.lib.time import utcnow

logger = get_logger("efhc.scheduler")

# Тип сигнатуры выполняемой корутины: async def job() -> Any
JobCallable = Callable[[], Awaitable[Any]]


# ----------------------------------------------------------------------
# Настройки планировщика (через .env)
# ----------------------------------------------------------------------


SETTINGS = SchedulerSettings()


# ----------------------------------------------------------------------
# Мягкие импорты задач (если модуля нет — задача будет скипаться)
# ----------------------------------------------------------------------


def _soft_import(path: str, name: str) -> Any:
    """Импорт: если модуля нет — возвращает None (задача скипается)."""
    try:
        module = __import__(path, fromlist=[name])
        return getattr(module, name)
    except Exception as e:  # pragma: no cover
        logger.debug("soft import failed: %s.%s -> %s", path, name, e)
        return None


# Сервисы-исполнители «единичных» тиков (каждые 10 минут)
ton_inbox_run_once = _soft_import(
    "app.scheduler.check_ton_inbox",
    "run_scheduled_maintenance",
)
withdrawals_network_run_once = _soft_import(
    "app.scheduler.withdrawals_processor",
    "run_network_reconciliation_once",
)
vip_check_run_once = _soft_import(
    "app.scheduler.check_vip_nft",
    "run_once",
)
archive_panels_run_once = _soft_import(
    "app.scheduler.archive_panels",
    "run_once",
)
update_ranks_run_once = _soft_import(
    "app.scheduler.update_ranks",
    "run_once",
)
tasks_autorestart_run_once = _soft_import(
    "app.scheduler.tasks_autorestart",
    "run_once",
)
ads_rotation_run_once = _soft_import(
    "app.scheduler.ads_rotation",
    "run_once",
)
ads_reward_reconciliation_run_once = _soft_import(
    "app.scheduler.ads_reward_reconciliation",
    "run_once",
)
ads_revenue_importer_run_once = _soft_import(
    "app.scheduler.ads_revenue_importer",
    "run_once",
)
reports_daily_run_once = _soft_import(
    "app.scheduler.reports_daily",
    "run_once",
)
financial_retention_run_once = _soft_import(
    "app.scheduler.financial_retention",
    "run_once",
)


def _scheduler_error_code(result: dict[str, Any], fallback: str) -> str:
    (
        'Keep existing machine codes; never persist arbitrary worker '
        'error text.'
    )
    for error_field in ("error_code", "error", "detail", "error_text"):
        candidate = result.get(error_field)
        if isinstance(candidate, str) and re.fullmatch(
            r"[A-Z][A-Z0-9_]{0,127}",
            candidate,
        ):
            return candidate
    return fallback


def _utcnow() -> datetime:
    """Служебная функция планировщика."""
    return cast(datetime, utcnow())


# ----------------------------------------------------------------------
# DailyGate — разовая «ежедневная» отработка внутри
# 10‑минутного цикла
# ----------------------------------------------------------------------
@dataclass
class DailyGate:
    """Запускает job не чаще 1 раза в window (обычно 24 ч)."""

    window: timedelta = field(default=timedelta(hours=24))
    last_run_at: datetime | None = None

    def due(self, now: datetime | None = None) -> bool:
        """Служебная функция планировщика."""
        now = now or _utcnow()
        if self.last_run_at is None:
            return True
        return (now - self.last_run_at) >= self.window

    def mark(self, now: datetime | None = None) -> None:
        """Служебная функция планировщика."""
        self.last_run_at = now or _utcnow()


# ----------------------------------------------------------------------
# Структуры задач
# ----------------------------------------------------------------------
@dataclass
class _Job:
    name: str
    factory: Callable[[], JobCallable]
    daily_gate: DailyGate | None = None
    backoff_sec: int = field(
        default_factory=lambda: int(SETTINGS.BACKOFF_START_SEC),
    )
    consecutive_failures: int = 0
    last_error: str | None = None
    running: bool = False
    next_allowed_at: datetime | None = None
    last_started_at: datetime | None = None
    last_finished_at: datetime | None = None
    last_duration_ms: int | None = None
    last_result: Any | None = None


# ----------------------------------------------------------------------
# Планировщик
# ----------------------------------------------------------------------


class SchedulerService:
    """Централизованный планировщик с единым будильником."""

    def __init__(
        self, settings: SchedulerSettings = SETTINGS, *,
        publish_background: bool = False,
    ):
        """Create an idle scheduler service."""
        self.s = settings
        self._publish_background = publish_background
        self._jobs: dict[str, _Job] = {}
        self._stop = asyncio.Event()
        self._lock = asyncio.Lock()
        self._main_task: asyncio.Task[None] | None = None
        self._ton_candidate_jobs: dict[
            Provider,
            Callable[[int, ProviderPassBudget], Awaitable[Any]],
        ] = {}
        self._ton_candidate_running: set[Provider] = set()
        self._ton_candidate_results: dict[Provider, str] = {}
        self._ton_runtime = False
        max_parallel = int(self.s.MAX_PARALLEL_TASKS or 1)
        max_parallel = max(1, max_parallel)
        self._sem = asyncio.Semaphore(max_parallel)

    @property
    def registered_job_names(self) -> tuple[str, ...]:
        """Return the exact registered production job set."""
        return tuple(self._jobs.keys())

    # -------------------------- Регистрация --------------------------

    def register_defaults(self, *, strict: bool = False) -> None:
        """Register every canonical EFHC background job.

        Production uses ``strict=True`` so a missing job entry fails
        startup instead of silently disabling automation.
        """

        def _factory_or_skip(
            callable_ref: JobCallable | None,
            label: str,
        ) -> Callable[[], JobCallable]:
            """Служебная функция планировщика."""

            async def _noop() -> dict[str, Any]:
                """Служебная функция планировщика."""
                logger.warning("%s unavailable — skip", label)
                return {"skipped": True, "reason": "unavailable"}

            async def _wrap() -> Any:
                """Служебная функция планировщика."""
                return await callable_ref()  # type: ignore[misc]

            if callable_ref is None:
                if strict:
                    raise RuntimeError(
                        f"required scheduler job unavailable: {label}"
                    )
                return lambda: _noop
            return lambda: _wrap

        # Ежедневная: reports_daily (через DailyGate).
        # Остальное — каждый тик.
        # Cycle 0070: temporal generation is a read-time projection.
        # Historical compatibility settlement is explicit/on-demand
        # only;
        # never schedule a global energy write pass.
        self._add_job(
            "check_ton_inbox",
            _factory_or_skip(
                ton_inbox_run_once,
                "check_ton_inbox",
            ),
        )
        self._add_job(
            "withdrawals_network_reconciliation",
            _factory_or_skip(
                withdrawals_network_run_once,
                "withdrawals_network_reconciliation",
            ),
        )
        self._add_job(
            "check_vip_nft",
            _factory_or_skip(
                vip_check_run_once,
                "check_vip_nft",
            ),
        )
        self._add_job(
            "archive_panels",
            _factory_or_skip(
                archive_panels_run_once,
                "archive_panels",
            ),
        )
        self._add_job(
            "update_ranks",
            _factory_or_skip(
                update_ranks_run_once,
                "update_ranks",
            ),
        )
        self._add_job(
            "tasks_autorestart",
            _factory_or_skip(
                tasks_autorestart_run_once,
                "tasks_autorestart",
            ),
        )
        self._add_job(
            "ads_rotation",
            _factory_or_skip(
                ads_rotation_run_once,
                "ads_rotation",
            ),
        )
        self._add_job(
            "ads_reward_reconciliation",
            _factory_or_skip(
                ads_reward_reconciliation_run_once,
                "ads_reward_reconciliation",
            ),
        )
        self._add_job(
            "ads_revenue_importer",
            _factory_or_skip(
                ads_revenue_importer_run_once,
                "ads_revenue_importer",
            ),
            daily=True,
        )
        self._add_job(
            "reports_daily",
            _factory_or_skip(
                reports_daily_run_once,
                "reports_daily",
            ),
            daily=True,
        )
        from app.services.journal_export_quota import (
            recover_expired_export_reserves,
        )

        self._add_job(
            "journal_export_reserve_recovery",
            lambda: recover_expired_export_reserves,
        )
        self._add_job(
            "financial_retention",
            _factory_or_skip(
                financial_retention_run_once,
                "financial_retention",
            ),
            daily=True,
        )

        from app.services.admin.admin_economy_monthly_service import (
            run_once as economy_monthly_run_once,
        )

        self._add_job(
            "economy_monthly",
            _factory_or_skip(economy_monthly_run_once, "economy_monthly"),
        )

        from app.services.admin.admin_economy_daily_service import (
            run_once as economy_daily_run_once,
        )
        self._add_job(
            "economy_daily",
            _factory_or_skip(economy_daily_run_once, "economy_daily"),
        )

        from app.services.admin.admin_storage_status_service import (
            run_once as storage_size_run_once,
        )

        self._add_job(
            "storage_database_size",
            _factory_or_skip(
                storage_size_run_once, "storage_database_size"
            ),
        )

        from app.services.daily_report_delivery import (
            run_daily_reports_once,
        )

        # The persistent control is read on each bounded tick and before
        # sending. Registration alone never authorizes a broadcast.
        self._add_job(
            "bot_daily_report",
            _factory_or_skip(
                run_daily_reports_once, "bot_daily_report"
            ),
        )

        from app.services.watcher_service import run_scheduled_sdk_pass

        self.register_ton_candidate_pair(
            tonapi=lambda slot, budget: run_scheduled_sdk_pass(
                "tonapi", slot, budget
            ),
            toncenter=lambda slot, budget: run_scheduled_sdk_pass(
                "toncenter", slot, budget
            ),
        )
        self._ton_runtime = True

        logger.info(
            "Scheduler: registered jobs: %s",
            list(self._jobs.keys()),
        )

    def _add_job(
        self,
        name: str,
        factory: Callable[[], JobCallable],
        daily: bool = False,
    ) -> None:
        """Служебная функция планировщика."""
        if name in self._jobs:
            raise ValueError(f"job '{name}' already registered")
        self._jobs[name] = _Job(
            name=name,
            factory=factory,
            daily_gate=(DailyGate() if daily else None),
            backoff_sec=int(self.s.BACKOFF_START_SEC),
        )

    def register_ton_candidate_pair(
        self,
        *,
        tonapi: Callable[[int, ProviderPassBudget], Awaitable[Any]],
        toncenter: Callable[[int, ProviderPassBudget], Awaitable[Any]],
    ) -> None:
        (
            'Attach two independent TON provider callbacks to this '
            'Scheduler.'
        )
        if self._main_task is not None or self._ton_candidate_jobs:
            raise RuntimeError(
                "TON candidate registration already fixed"
            )
        self._ton_candidate_jobs = {
            "tonapi": tonapi,
            "toncenter": toncenter,
        }

    def register_ton_watcher_qualification(
        self,
        *,
        window_start: int,
        window_end: int,
        limit: int,
        max_pages: int,
        settlement_references=None,
        resolve_references: bool = False,
        collect_state_candidates: bool = False,
        account_state_snapshot_seqno: int | None = None,
        qualify_attested_window: bool = False,
    ) -> None:
        (
            'Bind both SDK callbacks to the existing Watcher.\n'
            '\n'
            '        Explicit historical qualification entry point for '
            'isolated CI.\n'
            '        Financial qualification requires independently '
            'captured references and\n'
            '        the isolated CI environment enforced by the '
            'Watcher.\n'
            '        An exact historical snapshot can be shared by '
            'both qualification callbacks.\n'
            '        '
        )
        from app.services.watcher_service import run_sdk_candidate_pass

        if not 0 <= window_start < window_end:
            raise ValueError("invalid qualification window")

        async def run(
            provider: Provider, slot: int, budget: ProviderPassBudget
        ):
            return await run_sdk_candidate_pass(
                provider=provider,
                slot=slot,
                window_start=window_start,
                window_end=window_end,
                limit=limit,
                max_pages=max_pages,
                budget=budget,
                settlement_references=settlement_references,
                resolve_references=resolve_references,
                collect_state_candidates=collect_state_candidates,
                account_state_snapshot_seqno=account_state_snapshot_seqno,
                qualify_attested_window=qualify_attested_window,
            )

        self.register_ton_candidate_pair(
            tonapi=lambda slot, budget: run("tonapi", slot, budget),
            toncenter=lambda slot, budget: run(
                "toncenter", slot, budget
            ),
        )

    async def _run_ton_candidate_slot(
        self, provider: Provider, slot: int
    ) -> None:
        (
            'Cooperative request cutoff; never cancel an in-flight '
            'operation on phase.'
        )
        if provider in self._ton_candidate_running:
            return
        self._ton_candidate_running.add(provider)
        budget = ProviderPassBudget.start()
        outcome = "cancelled"
        provider_failed = False
        try:
            result = await self._ton_candidate_jobs[provider](
                slot, budget
            )
            if self._ton_runtime:
                provider_failed = bool(
                    result is not None and getattr(result, "errors", {})
                )
                transitions = getattr(
                    result, "progress_transitions", {}
                )
                outcome = (
                    "observed"
                    if set(transitions) == {"native", "jetton"}
                    and all(
                        x.get("coverage_proven") is True
                        for x in transitions.values()
                    )
                    else "partial"
                )
            else:
                outcome = (
                    "observed"
                    if getattr(result, "complete_scan", False)
                    else "partial"
                )
        except asyncio.CancelledError:
            raise
        except TimeoutError:
            outcome = "timeout"
            provider_failed = True
        except Exception:
            outcome = "error"
            provider_failed = True
            logger.warning("TON candidate %s slot failed", provider)
        finally:
            elapsed = budget.elapsed
            self._ton_candidate_results[provider] = outcome
            try:
                if elapsed > PASS_WARNING_SEC:
                    from app.services.\
                        scheduler_maintenance_service import (
                        record_provider_pass_warning,
                    )

                    try:
                        await record_provider_pass_warning(
                            provider=provider,
                            slot=slot,
                            elapsed=elapsed,
                            outcome=outcome,
                        )
                    except Exception:
                        logger.error(
                            (
                                'TON pass warning persistence failed: '
                                'provider=%s slot=%s'
                            ),
                            provider,
                            slot,
                        )
            finally:
                self._ton_candidate_running.discard(provider)
        if self._ton_runtime and provider_failed:
            from app.services.admin import (
                admin_ton_credentials_service as health,
            )
            try:
                await health.check_failed_provider_slot(provider, slot)
            except Exception:
                logger.warning("TON credential check unavailable")

    async def _ton_candidate_loop(self, provider: Provider) -> None:
        (
            'Absolute UTC phase; coalesce missed slots and never '
            'overlap self.\n'
            '\n'
            '        In-memory slot dispatch only. A callback must use '
            'persistent progress\n'
            '        and provider-specific database guard before '
            'runtime qualification.\n'
            '        '
        )
        last_dispatched: int | None = None
        while not self._stop.is_set():
            now = int(_utcnow().timestamp())
            slot = latest_due_slot(provider, now)
            if slot is not None and (
                last_dispatched is None or slot > last_dispatched
            ):
                if (
                    self._ton_runtime and last_dispatched is not None
                    and slot > last_dispatched + PERIOD_SEC
                ):
                    from app.services.admin import (
                        admin_ton_credentials_service as health,
                    )
                    try:
                        # Coalesce to the latest skipped phase.
                        await health.check_missed_provider_slot(
                            provider, slot - PERIOD_SEC
                        )
                    except Exception:
                        logger.warning("TON missed check unavailable")
                last_dispatched = slot
                await self._run_ton_candidate_slot(provider, slot)
                continue
            next_slot = (
                PHASE_SEC[provider]
                if slot is None
                else slot + PERIOD_SEC
            )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(
                    self._stop.wait(),
                    timeout=max(
                        0.01, next_slot - _utcnow().timestamp()
                    ),
                )

    async def _run_lifecycle(self) -> None:
        # Both provider loops are children of the existing scheduler
        # lifecycle.
        # They are not blocked by the common maintenance tick or its
        # semaphore.
        async with asyncio.TaskGroup() as group:
            group.create_task(self._loop())
            if self._ton_runtime:
                from app.services.ton_verification_dispatcher import (
                    run_dispatch_loop,
                )

                group.create_task(run_dispatch_loop(self._stop))
            else:
                # Explicit isolated qualification retains its original pair.
                for provider in self._ton_candidate_jobs:
                    group.create_task(self._ton_candidate_loop(provider))

    # ------------------------- Жизненный цикл ------------------------

    async def start(self) -> asyncio.Task[None]:
        """Start the long-running VPS scheduler exactly once."""
        if bool(self.s.SERVERLESS):
            raise RuntimeError(
                "SERVERLESS=true: use run_single_tick() instead"
            )
        if not self._jobs:
            raise RuntimeError("scheduler has no registered jobs")

        async with self._lock:
            if self._main_task is not None:
                if not self._main_task.done():
                    return self._main_task
                self._main_task = None
            self._stop.clear()
            logger.info(
                (
                    "Scheduler: start (%d jobs, interval=%ss, "
                    "timeout=%ss, max_parallel=%s)"
                ),
                len(self._jobs),
                self.s.INTERVAL_SEC,
                self.s.TASK_TIMEOUT_SEC,
                self.s.MAX_PARALLEL_TASKS,
            )
            self._write_health(
                status="starting",
                payload={"jobs": list(self._jobs)},
            )
            self._main_task = create_logged_task(
                self._run_lifecycle(),
                name="scheduler:main",
            )
            return self._main_task

    async def stop(self, *, timeout_sec: float = 30.0) -> None:
        """Request shutdown and await the main loop.

        A stuck job is cancelled after the bounded grace period so
        container termination cannot hang indefinitely.
        """
        self._stop.set()
        task = self._main_task
        if task is None:
            return
        try:
            await asyncio.wait_for(
                asyncio.shield(task),
                timeout=max(0.1, timeout_sec),
            )
        except TimeoutError:
            logger.error(
                "scheduler shutdown timed out after %ss; cancelling",
                timeout_sec,
            )
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        finally:
            # A cancelled waiter leaves the shielded task alive. An
            # older
            # waiter must also preserve a newer start's task reference.
            if self._main_task is task and task.done():
                self._main_task = None

    async def _background_start(
        self, source: BackgroundSource,
    ) -> BackgroundRun | None:
        if not self._publish_background:
            return None
        try:
            from app.services.scheduler_background_health import (
                begin_background_run,
            )

            return await begin_background_run(
                source, started_at=_utcnow(),
                interval_sec=self.s.INTERVAL_SEC,
                max_age_sec=self.s.HEALTH_MAX_AGE_SEC,
            )
        except Exception as exc:
            logger.warning(
                "Background launch evidence failed: %s", type(exc).__name__
            )
            return None

    async def _background_finish(
        self, run: BackgroundRun | None, *,
        tick: dict[str, Any] | None, next_due: datetime | None,
    ) -> None:
        if run is None:
            return
        try:
            from app.services.scheduler_background_health import (
                finish_background_run,
            )

            if tick is None:
                await finish_background_run(
                    run, finished_at=_utcnow(), next_due_at=next_due,
                    error_code="SCHEDULER_PASS_ERROR",
                )
                return
            started = datetime.fromisoformat(tick["started_at"])
            summary = make_background_pass(
                source=run.source, interval_sec=self.s.INTERVAL_SEC,
                max_age_sec=self.s.HEALTH_MAX_AGE_SEC,
                names=tuple(self._jobs), results=tick["jobs"],
                backoff={
                    name: job.last_error
                    for name, job in self._jobs.items()
                    if job.consecutive_failures and job.next_allowed_at
                    is not None and started < job.next_allowed_at
                },
            )
            await finish_background_run(
                run, finished_at=datetime.fromisoformat(tick["finished_at"]),
                next_due_at=next_due, summary=summary,
            )
        except Exception as exc:
            logger.warning(
                "Background finish evidence failed: %s", type(exc).__name__
            )

    async def run_single_tick(self) -> dict[str, Any]:
        """One externally invoked pass, without assuming a cron deadline."""
        run = await self._background_start("cron")
        try:
            tick = await self._run_single_tick_impl()
        except Exception:
            await self._background_finish(run, tick=None, next_due=None)
            raise
        await self._background_finish(run, tick=tick, next_due=None)
        return tick

    async def _run_single_tick_impl(self) -> dict[str, Any]:
        """Один проход тика (для Serverless /cron/tick)."""
        if self._ton_candidate_jobs and not self._ton_runtime:
            raise RuntimeError(
                
                    'TON candidate pair requires long-running '
                    'qualification lifecycle'
                
            )
        if self._ton_runtime:
            from app.services.ton_verification_dispatcher import (
                dispatch_scheduler_tick,
            )

            tick_task = asyncio.create_task(self._run_tick())
            await asyncio.gather(tick_task, dispatch_scheduler_tick())
            return tick_task.result()
        return await self._run_tick()

    # ------------------------------ Цикл -----------------------------

    async def _loop(self) -> None:
        """Служебная функция планировщика."""
        while not self._stop.is_set():
            run = await self._background_start("canonical")
            tick = None
            try:
                tick = await self._run_tick()
                self._write_health(
                    status=(
                        "ready"
                        if tick.get("status") == "ok"
                        else "degraded"
                    ),
                    payload=tick,
                )
            except Exception as e:  # pragma: no cover
                logger.exception(
                    "Scheduler loop error: %s", type(e).__name__
                )
                self._write_health(
                    status="error",
                    payload={"error": type(e).__name__},
                )

            # Интервал сна (с джиттером) — только в VPS-режиме.
            sleep_sec = int(self.s.INTERVAL_SEC)
            if int(self.s.JITTER_SEC) > 0:
                # «джиттер» без random: доля текущего времени,
                # чтобы не будить все инстансы строго одновременно.
                # не зависеть от глобального генератора.
                now_ms = int(_utcnow().timestamp() * 1000)
                jitter = now_ms % (int(self.s.JITTER_SEC) + 1)
                sleep_sec = max(0, sleep_sec - jitter)

            sleep_timeout = float(sleep_sec)
            if run is not None:
                # Preserve the actual wake deadline selected by the existing
                # interval/jitter, even if telemetry itself takes time.
                deadline = asyncio.get_running_loop().time() + sleep_timeout
                next_due = _utcnow() + timedelta(seconds=sleep_timeout)
                await self._background_finish(
                    run, tick=tick, next_due=next_due,
                )
                sleep_timeout = max(
                    0.0, deadline - asyncio.get_running_loop().time()
                )
            try:
                await asyncio.wait_for(
                    self._stop.wait(),
                    timeout=sleep_timeout,
                )
            except TimeoutError:
                continue

    # --------------------------- Исполнение тика ----------------------

    async def _run_tick(self) -> dict[str, Any]:
        """Служебная функция планировщика."""
        started_at = _utcnow()
        due_jobs = []

        now = started_at
        for job in self._jobs.values():
            if job.name == "economy_monthly":
                from app.services.admin.admin_economy_monthly_service import is_due

                if not is_due(now):
                    continue
            if job.name == "economy_daily":
                from app.services.admin import (
                    admin_economy_daily_service as daily_service,
                )

                if not daily_service.is_due(now):
                    continue
            if job.name == "storage_database_size":
                from app.services.admin import (
                    admin_storage_status_service as storage_service,
                )

                if not storage_service.is_due(now):
                    continue
            # DailyGate
            gate_due = True
            if job.daily_gate is not None:
                gate_due = job.daily_gate.due(now)
            if not gate_due:
                continue
            # Backoff
            if job.next_allowed_at is not None and (
                now < job.next_allowed_at
            ):
                continue
            due_jobs.append(job)

        results: dict[str, Any] = {}
        ok = 0
        failed = 0
        skipped = 0

        async def _runner(j: _Job) -> None:
            """Служебная функция планировщика."""
            nonlocal ok, failed, skipped
            async with self._sem:
                out = await self._run_job(j)
            results[j.name] = out
            if out.get("status") == "ok":
                ok += 1
            elif out.get("status") == "skipped":
                skipped += 1
            else:
                failed += 1

        runners = [_runner(j) for j in due_jobs]
        await asyncio.gather(*runners, return_exceptions=False)

        finished_at = _utcnow()
        delta = finished_at - started_at
        duration_ms = int(delta.total_seconds() * 1000)

        return {
            "status": "ok" if failed == 0 else "partial",
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "duration_ms": duration_ms,
            "jobs_total": len(self._jobs),
            "jobs_due": len(due_jobs),
            "jobs_ok": ok,
            "jobs_failed": failed,
            "jobs_skipped": skipped,
            "jobs": results,
        }

    async def _run_job(self, job: _Job) -> dict[str, Any]:
        """Служебная функция планировщика."""
        if job.running:
            return {"status": "skipped", "reason": "already_running"}

        job.running = True
        job.last_started_at = _utcnow()

        t0 = asyncio.get_event_loop().time()
        try:
            coro = job.factory()()
            res = await asyncio.wait_for(
                coro,
                timeout=float(self.s.TASK_TIMEOUT_SEC),
            )

            # Classify the actual outcome before resetting retry state
            # or
            # marking the daily gate. A returned error is not a
            # successful run.
            job.last_result = res
            status = "ok"
            detail = None
            if isinstance(res, dict):
                result_status = str(res.get("status") or "ok")
                if (
                    result_status
                    in {
                        "error",
                        "failed",
                        "partial",
                        "timeout_error",
                    }
                    or res.get("ok") is False
                ):
                    status = "error"
                    detail = _scheduler_error_code(
                        res,
                        result_status
                        if result_status
                        in {
                            "error",
                            "failed",
                            "partial",
                            "timeout_error",
                        }
                        else "failed",
                    )
                    job.last_result = None
                    job.consecutive_failures += 1
                    job.last_error = detail
                    self._apply_backoff(job)
                    logger.warning(
                        "Job '%s' returned failure: %s",
                        job.name,
                        detail,
                    )
                elif (
                    result_status == "skipped"
                    or res.get("skipped") is True
                ):
                    status = "skipped"
                    detail = str(res.get("reason") or "skipped")

            if status == "ok":
                job.consecutive_failures = 0
                job.last_error = None
                job.backoff_sec = int(self.s.BACKOFF_START_SEC)
                job.next_allowed_at = None
                if job.daily_gate is not None:
                    job.daily_gate.mark(_utcnow())

        except TimeoutError:
            job.consecutive_failures += 1
            job.last_error = "timeout"
            self._apply_backoff(job)
            status = "error"
            detail = "timeout"

        except Exception as e:
            job.consecutive_failures += 1
            job.last_error = type(e).__name__
            self._apply_backoff(job)
            logger.exception(
                "Job '%s' failed: %s", job.name, type(e).__name__
            )
            status = "error"
            detail = type(e).__name__

        finally:
            t1 = asyncio.get_event_loop().time()
            job.last_duration_ms = int((t1 - t0) * 1000)
            job.last_finished_at = _utcnow()
            job.running = False

        return {
            "status": status,
            "duration_ms": job.last_duration_ms,
            "failures": job.consecutive_failures,
            "next_allowed_at": (
                job.next_allowed_at.isoformat()
                if job.next_allowed_at
                else None
            ),
            "detail": detail,
            "result": job.last_result
            if status in {"ok", "skipped"}
            else None,
        }

    def _write_health(
        self,
        *,
        status: str,
        payload: dict[str, Any],
    ) -> None:
        """Atomically expose scheduler readiness without secrets."""
        path = Path(self.s.HEALTH_FILE)
        data = {
            "status": status,
            "updated_at": _utcnow().isoformat(),
            "pid": os.getpid(),
            "registered_jobs": list(self._jobs),
            "payload": payload,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(
            json.dumps(data, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        temp.replace(path)

    def _apply_backoff(self, job: _Job) -> None:
        """Экспоненциальный backoff с потолком."""
        base = int(self.s.BACKOFF_START_SEC)
        b = int(job.backoff_sec or base)
        b = max(0, b)
        max_b = int(self.s.BACKOFF_MAX_SEC)
        b = max(base, b * 2)
        b = min(max_b, b)
        job.backoff_sec = b
        job.next_allowed_at = _utcnow() + timedelta(seconds=b)


__all__ = [
    "SchedulerSettings",
    "SchedulerService",
]
