"""Returned worker outcomes must drive scheduler retry and daily gates."""
import asyncio
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from app.services import scheduler_service
from app.services.scheduler_service import SchedulerService, SchedulerSettings

pytestmark = pytest.mark.asyncio


def scheduler_with(worker, *, daily=True):
    service = SchedulerService(SchedulerSettings(
        BACKOFF_START_SEC=5, BACKOFF_MAX_SEC=20,
        TASK_TIMEOUT_SEC=1, MAX_PARALLEL_TASKS=1,
    ))
    service._add_job("synthetic", lambda: worker, daily=daily)
    return service, service._jobs["synthetic"]


@pytest.mark.parametrize("returned_status", ["error", "failed", "partial", "timeout_error"])
async def test_returned_failures_keep_backoff_and_do_not_mark_daily_gate(returned_status):
    worker = AsyncMock(return_value={"status": returned_status, "error_code": "UPSTREAM"})
    service, job = scheduler_with(worker)
    for expected_count, expected_delay in [(1, 10), (2, 20), (3, 20)]:
        out = await service._run_job(job)
        assert out["status"] == "error"
        assert out["detail"] == "UPSTREAM"
        assert job.consecutive_failures == expected_count
        assert job.backoff_sec == expected_delay
        assert job.next_allowed_at is not None
        assert job.daily_gate.last_run_at is None
        assert job.daily_gate.due()
        assert not job.running
    tick = await service.run_single_tick()
    assert tick["jobs_due"] == 0
    assert worker.await_count == 3
    job.next_allowed_at = job.last_started_at - timedelta(seconds=1)
    worker.return_value = {"status": "ok"}
    tick = await service.run_single_tick()
    assert tick["jobs_ok"] == 1
    assert job.consecutive_failures == 0
    assert job.backoff_sec == 5
    assert job.next_allowed_at is None
    assert job.last_error is None
    assert job.daily_gate.last_run_at is not None
    assert not job.daily_gate.due()


@pytest.mark.parametrize("payload", [
    {"status": "skipped", "reason": "advisory_lock_held"},
    {"skipped": True, "reason": "retention_lock_busy"},
    {"skipped": True, "reason": "unavailable"},
])
async def test_skipped_worker_does_not_mark_success_or_daily_gate(payload):
    worker = AsyncMock(return_value=payload)
    service, job = scheduler_with(worker)
    tick = await service.run_single_tick()
    assert tick["jobs_ok"] == 0
    assert tick["jobs_skipped"] == 1
    assert tick["jobs"]["synthetic"]["result"] == payload
    assert job.daily_gate.last_run_at is None
    assert job.consecutive_failures == 0
    worker.return_value = {"status": "ok"}
    assert (await service.run_single_tick())["jobs_ok"] == 1


async def test_raised_error_then_returned_error_uses_same_retry_chain():
    worker = AsyncMock(side_effect=[RuntimeError("network"), {"status": "error"}])
    service, job = scheduler_with(worker)
    assert (await service._run_job(job))["failures"] == 1
    assert (await service._run_job(job))["failures"] == 2
    assert job.backoff_sec == 20
    assert job.daily_gate.last_run_at is None


async def test_cancelled_job_releases_running_flag_without_marking_success():
    worker = AsyncMock(side_effect=asyncio.CancelledError)
    service, job = scheduler_with(worker)
    with pytest.raises(asyncio.CancelledError):
        await service._run_job(job)
    assert not job.running
    assert job.daily_gate.last_run_at is None
    assert job.consecutive_failures == 0


async def test_tasks_maintenance_boolean_failure_is_not_success():
    # tasks_autorestart.run_once returns this existing contract on exception.
    payload = {"ok": False, "deleted": 0, "retention_days": 45, "error": "DB_FAILURE"}
    worker = AsyncMock(return_value=payload)
    service, job = scheduler_with(worker)
    tick = await service.run_single_tick()
    assert tick["status"] == "partial"
    assert tick["jobs_failed"] == 1
    assert tick["jobs_ok"] == 0
    assert tick["jobs"]["synthetic"]["detail"] == "DB_FAILURE"
    assert job.consecutive_failures == 1
    assert job.daily_gate.last_run_at is None


async def test_cancelled_stop_waiter_retains_running_lifecycle(monkeypatch):
    service, _ = scheduler_with(AsyncMock())
    entered = asyncio.Event()
    release = asyncio.Event()

    async def lifecycle():
        entered.set()
        await release.wait()

    monkeypatch.setattr(service, "_run_lifecycle", lifecycle)
    monkeypatch.setattr(service, "_write_health", Mock())
    active = await service.start()
    stop_waiter = asyncio.create_task(service.stop())
    restarted = None
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        await asyncio.wait_for(service._stop.wait(), timeout=1)
        stop_waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stop_waiter

        assert not active.done()
        restarted = await service.start()
        assert restarted is active
        assert service._stop.is_set()
    finally:
        release.set()
        if restarted is not None and restarted is not active:
            await restarted
        await active
        await service.stop()
    assert service._main_task is None


async def test_scheduler_lifecycle_dispatches_provider_slots_during_maintenance(monkeypatch):
    maintenance_entered = asyncio.Event()
    tonapi_entered = asyncio.Event()
    toncenter_completed = asyncio.Event()
    release = asyncio.Event()
    slots = {}

    async def maintenance():
        maintenance_entered.set()
        await release.wait()

    async def tonapi(slot, budget):
        slots["tonapi"] = slot
        tonapi_entered.set()
        await release.wait()

    async def toncenter(slot, budget):
        slots["toncenter"] = slot
        toncenter_completed.set()

    service, _ = scheduler_with(maintenance, daily=False)
    service.register_ton_candidate_pair(tonapi=tonapi, toncenter=toncenter)
    monkeypatch.setattr(scheduler_service, "_utcnow", lambda: datetime.fromtimestamp(2700, UTC))
    monkeypatch.setattr(service, "_write_health", Mock())
    active = await service.start()
    try:
        await asyncio.wait_for(asyncio.gather(
            maintenance_entered.wait(), tonapi_entered.wait(), toncenter_completed.wait(),
        ), timeout=1)
        assert slots == {"tonapi": 1800, "toncenter": 2700}
        assert not active.done()
    finally:
        release.set()
        await service.stop()
    assert active.done() and not active.cancelled()

async def test_scheduler_health_redacts_free_form_failure_credentials(tmp_path):
    secret = "synthetic-scheduler-secret"
    worker = AsyncMock(side_effect=[
        RuntimeError("token=" + secret),
        {"status": "error", "error_text": "token=" + secret, "error_code": "UPSTREAM"},
    ])
    service, job = scheduler_with(worker)
    # The test's own disposable health file, never a running server.
    service.s.HEALTH_FILE = str(tmp_path / "scheduler-health.json")
    first = await service._run_job(job)
    assert first["detail"] == "RuntimeError"
    assert job.last_error == "RuntimeError"
    second = await service._run_job(job)
    assert second["detail"] == "UPSTREAM"
    assert second["failures"] == 2
    assert job.last_result is None
    service._write_health(status="degraded", payload={"jobs": [first, second]})
    raw = (tmp_path / "scheduler-health.json").read_text()
    assert secret not in raw
    parsed = json.loads(raw)
    assert parsed["status"] == "degraded"
    assert parsed["payload"]["jobs"][1]["detail"] == "UPSTREAM"
