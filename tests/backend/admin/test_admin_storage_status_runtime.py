from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from app import deps
from app.crud import system_health_crud
from app.routes import admin_observability_routes as routes
from app.services.admin import admin_storage_status_service as service
from app.services.admin import neon_test_quota_adapter as quota_adapter
from fastapi import FastAPI
from sqlalchemy import text


def volume(now, *, occupied=8000, available=2000,
           source="postgresql_volume"):
    return service.measure_volume(
        source=source, observed_at=now, total=occupied+available,
        occupied=occupied, available=available, reserved=0,
    )


def test_database_capacity_growth_and_forecast_exact():
    now = datetime(2026, 12, 30, tzinfo=UTC)
    # The volume itself is 90% occupied; DB uses only 5/6 of its own
    # potential capacity, so the old total-volume threshold is wrong.
    storage = volume(now, occupied=9000, available=1000)
    assert service.database_capacity(5000, storage) == (
        6000, 8333, "warning"
    )
    for db, free, points, expected in [
        (7999, 2001, 7999, "normal"),
        (8000, 2000, 8000, "warning"),
        (8999, 1001, 8999, "warning"),
        (9000, 1000, 9000, "critical"),
        (10000, 0, 10000, "critical"),
    ]:
        assert service.database_capacity(
            db, volume(now, occupied=10000, available=free)
        ) == (db + free, points, expected)
    assert service.database_capacity(10001, storage) == (
        None, None, None
    )
    assert service.database_capacity(5000, None) == (None, None, None)
    assert service.database_capacity(
        5000, volume(now, source="application_filesystem")
    ) == (None, None, None)
    current = service.SizeObservation(now, 6000)
    history = [
        service.SizeObservation(now-timedelta(hours=24), 5900),
        service.SizeObservation(now-timedelta(days=7,minutes=30), 5300),
        service.SizeObservation(now-timedelta(days=30,hours=2), 3000),
    ]
    day = service.observed_growth(current, history, hours=24)
    week = service.observed_growth(current, history, hours=168)
    assert day is not None and day.delta_bytes == "100"
    assert week is not None and week.delta_bytes == "700"
    assert week.elapsed_seconds == 606600
    assert service.average_daily_growth(day) == 100
    assert service.average_daily_growth(week) == 99
    assert service.observed_growth(current, history, hours=720) is None
    assert service.forecast_days(6000, 10000, day, threshold=80) == 20
    assert service.forecast_days(6000, 10000, day, threshold=90) == 30
    assert service.forecast_days(9000, 10000, day, threshold=80) == 0
    assert service.forecast_days(6000, None, day, threshold=80) is None
    shrinking = service.observed_growth(
        service.SizeObservation(now, 5800), history, hours=24
    )
    assert service.average_daily_growth(shrinking) == -100
    assert service.forecast_days(5800, 10000, shrinking,
                                 threshold=80) is None
    assert service.observed_growth(current, [], hours=24) is None
    assert service.forecast_days(6000, 10000, None, threshold=90) is None


@pytest.mark.asyncio
async def test_hourly_ring_is_bounded_and_preserves_real_observation(
    db_session, monkeypatch,
):
    now = datetime.now(UTC)

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is not None else now.replace(tzinfo=None)

    monkeypatch.setattr(service, "datetime", FixedClock)
    hour = service._hour(now)
    key = service._sample_key(hour)
    assert len({
        service._sample_key(hour+n) for n in range(2000)
    }) == 745
    expected = await system_health_crud.database_size(db_session)
    assert await service.observe_database_size(db_session, now=now) == hour
    stored = await system_health_crud.read_storage_observations(
        db_session, [key]
    )
    observation = service._parse_observation(key, stored[key])
    assert observation is not None
    assert observation.database_bytes == expected
    assert service._hour(observation.observed_at) == hour

    async def must_not_measure(_db):
        pytest.fail("already observed hour must not repeat database query")

    monkeypatch.setattr(system_health_crud, "database_size",
                        must_not_measure)
    assert await service.observe_database_size(db_session, now=now) == hour
    assert await system_health_crud.read_storage_observations(
        db_session, [key]
    ) == stored


@pytest.mark.asyncio
async def test_storage_status_is_exact_read_only_and_source_bound(
    db_session, monkeypatch,
):
    now = datetime(2026, 12, 30, tzinfo=UTC)
    sample = {
        "schema": "efhc_storage_status",
        "source": "postgresql_volume",
        "observed_at": now.isoformat(),
        "total_bytes": 10000,
        "occupied_bytes": 8000,
        "available_bytes": 2000,
        "reserved_bytes": 0,
    }
    parsed = service.parse_storage_metric(
        json.dumps(sample).encode(), now=now
    )
    assert parsed is not None and parsed.available_bytes == "2000"
    for bad in [
        {"total_bytes": -1}, {"occupied_bytes": True},
        {"available_bytes": 1}, {"source": "application_filesystem"},
        {"observed_at": "2026-12-29T00:00:00Z"},
        {"observed_at": "2026-12-31T00:00:00Z"},
        {"untrusted": 1},
    ]:
        payload = json.dumps({**sample, **bad}).encode()
        assert service.parse_storage_metric(payload, now=now) is None
    assert service.parse_storage_metric(b"x" * 4097, now=now) is None
    duplicate = json.dumps(sample)[:-1] + ', "schema": "bad"}'
    assert service.parse_storage_metric(
        duplicate.encode(), now=now
    ) is None

    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setattr(service, "_read_metric_bytes", lambda: None)
    monkeypatch.setattr(
        service, "_application_volume",
        lambda timestamp: volume(
            timestamp, source="application_filesystem",
            occupied=9000, available=1000,
        ),
    )
    expected = str((await db_session.execute(
        text("SELECT pg_database_size(current_database())")
    )).scalar_one())
    assert str(await system_health_crud.database_size(db_session)) == (
        expected
    )

    app = FastAPI()
    app.include_router(routes.router)

    async def db_override():
        yield db_session

    async def admin():
        return deps.VerifiedAdminPrincipal(
            global_id=88, admin_id=1, role="SuperAdmin", is_admin=True,
            auth_source="isolated-postgresql-test",
        )

    app.dependency_overrides[routes.get_db] = db_override
    url = "/admin/observability/storage"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://isolated",
    ) as client:
        assert (await client.get(url)).status_code == 401
        app.dependency_overrides[routes.require_admin] = admin
        response = await client.get(url)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["database_bytes"] == expected
        assert body["database_storage_relation"] == "unknown"
        assert body["postgresql_storage"] is None
        assert body["database_quota"] is None
        assert body["database_capacity_source"] is None
        assert body["application_storage"]["occupied_bytes"] == "9000"
        assert body["database_capacity_bytes"] is None
        assert body["database_level"] is None
        assert body["forecast_to_90_days"] is None
        assert body["growth_24h"] is None
        # The provider environment variable has no effect.
        monkeypatch.delenv("RENDER")
        response = await client.get(url)
        assert response.status_code == 200
        assert response.json()["database_storage_relation"] == "unknown"
        assert response.json()["application_storage"]["available_bytes"] == "1000"
        size = int(expected)
        valid_file = {
            **sample,
            "observed_at": datetime.now(UTC).isoformat(),
            "total_bytes": 2 * size,
            "occupied_bytes": size,
            "available_bytes": size,
        }
        monkeypatch.setenv("RENDER", "true")
        monkeypatch.setattr(
            service, "_read_metric_bytes",
            lambda: json.dumps(valid_file).encode(),
        )
        response = await client.get(url)
        assert response.status_code == 200
        body = response.json()
        assert body["database_storage_relation"] == "local"
        assert body["application_storage"] is not None
        assert body["database_capacity_bytes"] == str(2 * size)
        assert body["database_usage_basis_points"] == 5000
        assert body["database_level"] == "normal"
        assert body["database_capacity_source"] == "postgresql_volume"
    assert set(app.openapi()["paths"][url]) == {"get"}


def test_neon_quota_exact_scope_and_capacity(monkeypatch):
    now = datetime.now(UTC)
    names = {
        "EFHC_TEST_NEON_QUOTA_ENABLED": "1",
        "EFHC_DEMO_ENABLED": "1",
        "DEMO_DATASET": "genesis",
        "ENV": "local",
        "ALLOW_REAL_FUNDS": "false",
        "EFHC_TEST_NEON_PROJECT_ID": quota_adapter._PROJECT,
        "EFHC_TEST_NEON_BRANCH_ID": quota_adapter._BRANCH,
        "EFHC_TEST_NEON_API_KEY": "synthetic-test-only",
        "DATABASE_URL": f"postgresql://user@{quota_adapter._HOST}/db",
        "DEMO_DATABASE_URL": f"postgresql://user@{quota_adapter._HOST}/db",
    }
    for name, value in names.items():
        monkeypatch.setenv(name, value)
    assert quota_adapter.configured_key() == "synthetic-test-only"
    for name, wrong in [
        ("ENV", "prod"),
        ("EFHC_DEMO_ENABLED", "0"),
        ("EFHC_TEST_NEON_BRANCH_ID", "wrong"),
        ("DATABASE_URL", "postgresql://user@invalid.example/db"),
        ("EFHC_TEST_NEON_API_KEY", ""),
    ]:
        with monkeypatch.context() as edit:
            edit.setenv(name, wrong)
            assert quota_adapter.configured_key() is None
    project = {"project": {
        "id": quota_adapter._PROJECT,
        "branch_logical_size_limit_bytes": 10000,
    }}
    branch = {"branch": {
        "id": quota_adapter._BRANCH,
        "project_id": quota_adapter._PROJECT,
        "logical_size": 9000,
    }}
    quota = quota_adapter.parse_provider_quota(
        project, branch, moment=now,
    )
    assert quota is not None and quota.available_bytes == "1000"
    assert service.database_capacity(5000, None, quota) == (
        6000, 8333, "warning",
    )
    assert service.database_capacity(9001, None, quota) == (
        None, None, None,
    )
    assert service.database_capacity(
        5000, volume(now), quota
    ) == (7000, 7142, "normal")
    assert quota_adapter.read_cached_quota(
        quota.model_dump_json(), now=now,
    ) == quota
    assert quota_adapter.read_cached_quota(
        quota.model_dump_json(), now=now+timedelta(hours=2),
    ) is None
    assert quota_adapter.parse_provider_quota(
        project, {"branch": {**branch["branch"], "id": "wrong"}},
        moment=now,
    ) is None
    assert quota_adapter.parse_provider_quota(
        project, {"branch": {**branch["branch"], "logical_size": True}},
        moment=now,
    ) is None


@pytest.mark.asyncio
async def test_neon_quota_http_and_durable_hourly_observation(
    db_session, monkeypatch,
):
    now = datetime.now(UTC)
    calls = []

    def provider(request):
        assert request.method == "GET"
        assert request.url.host == "console.neon.tech"
        assert request.headers["Authorization"] == "Bearer synthetic"
        calls.append(request.url.path)
        if request.url.path.endswith(quota_adapter._PROJECT):
            return httpx.Response(200, json={"project": {
                "id": quota_adapter._PROJECT,
                "branch_logical_size_limit_bytes": 10000,
            }})
        return httpx.Response(200, json={"branch": {
            "id": quota_adapter._BRANCH,
            "project_id": quota_adapter._PROJECT,
            "logical_size": 9000,
        }})

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        quota_adapter.httpx, "AsyncClient",
        lambda **kw: client_type(
            **kw, transport=httpx.MockTransport(provider),
        ),
    )
    monkeypatch.setattr(
        quota_adapter, "configured_key", lambda: "synthetic",
    )
    await service.observe_test_quota(db_session, now=now)
    assert len(calls) == 2
    assert (await service._read_test_quota(
        db_session, now=datetime.now(UTC)
    )).available_bytes == "1000"
    await service.observe_test_quota(db_session, now=now)
    assert len(calls) == 2
    monkeypatch.setattr(
        quota_adapter, "configured_key", lambda: None,
    )
    assert await service._read_test_quota(
        db_session, now=datetime.now(UTC)
    ) is None
