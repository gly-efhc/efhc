"""Genesis TEST must not disable the canonical hourly ranking job with energy."""
from pathlib import Path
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
