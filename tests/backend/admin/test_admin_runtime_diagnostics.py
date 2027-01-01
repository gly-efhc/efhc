"""On-demand runtime observations; no real DB, Docker or server."""
from datetime import UTC, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core import runtime_resources as resources
from app.services.admin import admin_runtime_diagnostics_service as svc


@pytest.mark.asyncio
async def test_release_fails_closed_without_host(monkeypatch):
    monkeypatch.setattr(svc, "_production", lambda: True)
    host = AsyncMock(return_value=None)
    test = AsyncMock(return_value={"cpu_cores": 10, "cpu_percent": 99})
    monkeypatch.setattr(svc, "_host", host)
    monkeypatch.setattr(svc, "observe_test_container", test)
    result = await svc.read_runtime_resources()
    host.assert_awaited_once_with("/telemetry/runtime")
    test.assert_not_awaited()
    assert result.source == "vps_host"
    assert result.available is False
    assert result.cpu_percent is None


@pytest.mark.asyncio
async def test_test_scope_uses_only_container(monkeypatch):
    monkeypatch.setattr(svc, "_production", lambda: False)
    host = AsyncMock(return_value=None)
    test = AsyncMock(return_value={"cpu_cores": 2, "cpu_percent": 12.5})
    monkeypatch.setattr(svc, "_host", host)
    monkeypatch.setattr(svc, "observe_test_container", test)
    result = await svc.read_runtime_resources()
    host.assert_not_awaited()
    test.assert_awaited_once()
    assert result.source == "test_cgroup"
    assert result.cpu_percent == 12.5 and result.available


@pytest.mark.asyncio
async def test_cgroup_reads_bounded_fixture(tmp_path, monkeypatch):
    monkeypatch.setattr(resources, "_ROOT", tmp_path)
    monkeypatch.setattr(resources, "_scope", lambda: tmp_path)
    fixtures = {
        "cpuset.cpus.effective": "0-1",
        "cpu.max": "100000 100000",
        "memory.max": "1000",
        "memory.current": "400",
        "memory.swap.max": "max",
    }
    for name, value in fixtures.items():
        (tmp_path / name).write_text(value, encoding="ascii")
    counters = iter((1000, 126000))
    monkeypatch.setattr(
        resources, "_usage", lambda _root: next(counters),
    )
    ticks = iter((10.0, 10.25))
    monkeypatch.setattr(resources, "time", SimpleNamespace(
        monotonic=lambda: next(ticks)
    ))
    monkeypatch.setattr(resources, "asyncio", SimpleNamespace(
        sleep=AsyncMock()
    ))
    data = await resources.observe_test_container()
    assert data == {
        "cpu_cores": 1.0, "cpu_percent": 50.0,
        "ram": {"total_bytes": "1000", "used_bytes": "400",
                "available_bytes": "600"},
    }


@pytest.mark.asyncio
async def test_service_map_uses_separate_host_request(monkeypatch):
    monkeypatch.setattr(svc, "_production", lambda: True)
    now = datetime.now(UTC)
    host = AsyncMock(return_value={"services": [{
        "name": "backend", "state": "running",
        "restart_count": 2, "started_at": now.isoformat(),
    }]})
    monkeypatch.setattr(svc, "_host", host)
    monkeypatch.setattr(svc, "runtime_observability", SimpleNamespace(
        snapshot=lambda: {"uptime_sec": 45.0}
    ))
    result = await svc.read_runtime_services()
    host.assert_awaited_once_with("/telemetry/services")
    assert result.backend_uptime_sec == 45.0
    assert result.services[0].restart_count == 2


def host_module():
    script = Path(__file__).resolve().parents[3] / (
        "scripts/release/backup_broker.py"
    )
    spec = spec_from_file_location("fixture_backup_broker", script)
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_host_metrics_are_only_synthetic_proc_observation(monkeypatch):
    host = host_module()
    samples = iter(((100, 50, 8), (200, 80, 8)))
    monkeypatch.setattr(host, "_host_cpu", lambda: next(samples))
    monkeypatch.setattr(host, "_host_memory", lambda: {
        "ram": {"total_bytes": "1000", "used_bytes": "200",
                "available_bytes": "800"}
    })
    monkeypatch.setattr(host, "time", SimpleNamespace(sleep=lambda _: None))
    result = host.host_runtime_metrics()
    assert result["source"] == "vps_host"
    assert result["cpu_cores"] == 8 and result["cpu_percent"] == 70
    assert result["ram"]["available_bytes"] == "800"


def test_service_map_fixed_project_and_inspect_fields(monkeypatch):
    host = host_module()
    identifier = "a" * 64
    calls = []

    def fake_output(args, **kwargs):
        calls.append(args)
        if "ps" in args:
            return identifier.encode()
        assert "inspect" in args and identifier in args
        assert ".Config.Env" not in " ".join(args)
        return (
            b'["fixture","backend","running",2,'
            b'"2027-01-01T00:00:00Z"]'
        )

    monkeypatch.setattr(host, "run_output", fake_output)
    result = host.host_service_states("fixture")
    assert len(calls) == 2
    assert "label=com.docker.compose.project=fixture" in calls[0]
    assert result["services"][0]["restart_count"] == 2
    assert host.host_service_states("../escape") == {"services": []}
