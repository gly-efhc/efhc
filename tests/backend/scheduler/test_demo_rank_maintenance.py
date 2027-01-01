"""Genesis TEST must not disable the canonical hourly ranking job with energy."""
from pathlib import Path
from datetime import UTC, datetime, timedelta
import asyncio
import importlib.util
from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
async def test_collection_only_lifecycle_runs_rank_catchup(monkeypatch):
    root = Path(__file__).resolve().parents[3]
    path = root / "environments/test/demo_backend/scheduler.py"
    spec = importlib.util.spec_from_file_location("rank_maintenance_adapter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stop = asyncio.Event()

    async def refresh():
        stop.set()

    job = AsyncMock(side_effect=refresh)
    monkeypatch.setattr(module, "refresh_hourly_ranks", job)
    await asyncio.wait_for(module.periodic_maintenance(
        stop, energy_enabled=False, energy_period=600, collection_period=600,
    ), timeout=2)
    job.assert_awaited_once()


@pytest.mark.asyncio
async def test_demo_daily_economy_runs_and_records_partial(monkeypatch):
    from app.services.admin import admin_economy_daily_service as daily
    from app.services.admin import admin_economy_monthly_service as monthly
    from app.services.admin import admin_storage_status_service as storage
    from app.services import scheduler_background_health as health

    root = Path(__file__).resolve().parents[3]
    path = root / "environments/test/demo_backend/scheduler.py"
    spec = importlib.util.spec_from_file_location("economy_maintenance_adapter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stop = asyncio.Event()
    due = (datetime.now(UTC) + timedelta(seconds=600)).isoformat()
    daily_job = AsyncMock(return_value={
        "status": "partial", "state": "recorded_stock_pending",
        "error_code": "ECONOMY_DAILY_STOCK_PENDING", "next_due_at": due,
    })
    monkeypatch.setattr(daily, "run_once", daily_job)
    monkeypatch.setattr(monthly, "run_once", AsyncMock(return_value={
        "status": "ok", "state": "not_due", "next_due_at": due,
    }))
    monkeypatch.setattr(storage, "run_once", AsyncMock(return_value={"status": "ok"}))
    monkeypatch.setattr(health, "begin_background_run", AsyncMock(return_value=object()))

    async def finish(_run, *, finished_at, next_due_at, summary):
        evidence = {item.name: item for item in summary.jobs}
        assert evidence["economy_daily"].status == "failed"
        assert evidence["economy_daily"].error_code == "ECONOMY_DAILY_STOCK_PENDING"
        assert evidence["economy_monthly"].status == "not_due"
        assert summary.interval_sec == 600
        assert next_due_at >= finished_at + timedelta(seconds=590)
        stop.set()

    finished = AsyncMock(side_effect=finish)
    monkeypatch.setattr(health, "finish_background_run", finished)
    await asyncio.wait_for(module.periodic_maintenance(
        stop, energy_enabled=False, energy_period=600, collection_period=None,
        publish_background=True,
    ), timeout=2)
    daily_job.assert_awaited_once()
    finished.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_demo_shop_recovery_only_in_enabled_lifecycle(monkeypatch, enabled):
    from app.services.admin import admin_economy_daily_service as daily
    from app.services.admin import admin_economy_monthly_service as monthly
    from app.services.admin import admin_storage_status_service as storage
    from app.services import scheduler_background_health as health

    root = Path(__file__).resolve().parents[3]
    path = root / "environments/test/demo_backend/scheduler.py"
    spec = importlib.util.spec_from_file_location("shop_maintenance_adapter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    stop = asyncio.Event()
    due = (datetime.now(UTC) + timedelta(seconds=600)).isoformat()
    for service in (daily, monthly, storage):
        monkeypatch.setattr(service, "run_once", AsyncMock(return_value={
            "status": "ok", "state": "not_due", "next_due_at": due,
        }))
    job = AsyncMock(return_value={"status": "ok"})
    monkeypatch.setattr(module, "recover_test_shop_payments", job)
    monkeypatch.setattr(health, "begin_background_run", AsyncMock(return_value=object()))

    async def finish(_run, *, finished_at, next_due_at, summary):
        evidence = {item.name: item for item in summary.jobs}
        assert ("shop_payments_sync" in evidence) is enabled
        assert next_due_at >= finished_at + timedelta(seconds=590)
        if enabled:
            assert evidence["shop_payments_sync"].status == "ok"
        stop.set()

    monkeypatch.setattr(health, "finish_background_run", AsyncMock(side_effect=finish))
    await asyncio.wait_for(module.periodic_maintenance(
        stop, energy_enabled=False, energy_period=600, collection_period=None,
        publish_background=True, shop_recovery_enabled=enabled,
    ), timeout=2)
    assert job.await_count == int(enabled)
