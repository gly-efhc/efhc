from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest
from app import deps
from app.crud import system_health_crud
from app.routes import admin_observability_routes as routes
from app.services.admin import admin_storage_status_service as service
from fastapi import FastAPI
from sqlalchemy import text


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
    assert parsed is not None and parsed.level == "warning"
    for occupied, expected in [
        (7999, "normal"), (8000, "warning"),
        (8999, "warning"), (9000, "critical"),
    ]:
        measured = service.measure_volume(
            source="render_application", observed_at=now,
            total=10000, occupied=occupied,
            available=10000-occupied, reserved=0,
        )
        assert measured.level == expected
    for bad in [
        {"total_bytes": -1}, {"occupied_bytes": True},
        {"available_bytes": 1}, {"source": "render_application"},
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
        service, "_render_volume",
        lambda timestamp: service.measure_volume(
            source="render_application", observed_at=timestamp,
            total=10000, occupied=9000, available=1000, reserved=0,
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
        assert body["runtime_kind"] == "render"
        assert body["postgresql_storage"] is None
        assert body["render_application"]["level"] == "critical"
        monkeypatch.delenv("RENDER")
        response = await client.get(url)
        assert response.status_code == 200
        assert response.json()["postgresql_storage"] is None
        assert response.json()["render_application"] is None
        assert response.json()["runtime_kind"] == "non_render"
        valid_file = {
            **sample,
            "observed_at": datetime.now(UTC).isoformat(),
        }
        monkeypatch.setattr(
            service, "_read_metric_bytes",
            lambda: json.dumps(valid_file).encode(),
        )
        response = await client.get(url)
        assert response.status_code == 200
        assert response.json()["render_application"] is None
        assert response.json()["postgresql_storage"]["level"] == (
            "warning"
        )
    assert set(app.openapi()["paths"][url]) == {"get"}
