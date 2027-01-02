"""Synthetic backup broker; tests never touch a database or VPS."""
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from app.deps import get_db, require_admin
from app.routes import admin_backup_routes as routes
from app.services.admin.admin_rbac import EFHC_SUPERADMIN_GLOBAL_ID
from fastapi import FastAPI

BACKUP = "efhc-recovery-20270101T020000Z-fixture.tar.gz.enc"
JOB = "12345678-1234-4234-8234-123456789abc"
KEY = "22222222-2222-4222-8222-222222222222"
BYTES = b"synthetic ciphertext"
HASH = hashlib.sha256(BYTES).hexdigest()
ITEM = {
    "id": BACKUP,
    "created_at": "2027-01-01T02:00:00Z",
    "size_bytes": len(BYTES),
    "sha256": HASH,
}


class FixtureStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield BYTES


@pytest.fixture
def setup(monkeypatch):
    events = []
    db = SimpleNamespace(commit=AsyncMock())

    async def audit(*args, **kwargs):
        assert kwargs["required"] is True
        events.append("audit")

    async def commit():
        events.append("commit")

    db.commit.side_effect = commit
    monkeypatch.setattr(routes.AdminLogger, "write", audit)
    monkeypatch.setattr(routes, "_tickets", routes.TicketRegistry())
    principal = SimpleNamespace(
        id=36, admin_id=36, role="SuperAdmin",
        global_id=EFHC_SUPERADMIN_GLOBAL_ID,
    )
    state = SimpleNamespace(
        events=events, principal=principal,
        unavailable=False, malformed=False,
        bad_digest=False,
    )

    def handler(request):
        if state.unavailable:
            raise httpx.ConnectError("unavailable", request=request)
        path = request.url.path
        events.append((request.method, path))
        if path == "/backup/status":
            return httpx.Response(
                200, json={"available": True, "active_job": None},
            )
        if path == "/backup/backups":
            return httpx.Response(200, json={"items": [ITEM]})
        if path == "/backup/jobs":
            assert events[-3:-1] == ["audit", "commit"]
            return httpx.Response(202, json={
                "id": JOB, "kind": "full", "state": "queued",
            })
        if path == f"/backup/backups/{BACKUP}/full":
            headers = {
                "Content-Length": str(len(BYTES)),
                "Content-Type": "application/octet-stream",
                "Content-Disposition": (
                    f'attachment; filename="{BACKUP}"'
                ),
                "X-Checksum-SHA256": (
                    "a" * 64 if state.bad_digest else HASH
                ),
            }
            if state.malformed:
                headers["Content-Disposition"] = "attachment"
            if request.method == "HEAD":
                assert "commit" in events
                return httpx.Response(200, headers=headers)
            return httpx.Response(
                200, headers=headers, stream=FixtureStream(),
            )
        return httpx.Response(404)

    monkeypatch.setattr(routes, "_broker_client", lambda: (
        httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://fixture",
        )
    ))
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[require_admin] = lambda: principal
    app.dependency_overrides[get_db] = lambda: db
    state.app = app
    return state


def browser(state):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=state.app),
        base_url="http://fixture",
    )


@pytest.mark.asyncio
async def test_owner_and_absent_socket(setup):
    async with browser(setup) as client:
        result = await client.get("/admin/backups")
        assert result.status_code == 200
        assert result.json()["items"] == [ITEM]
        setup.unavailable = True
        result = await client.get("/admin/backups")
        assert result.json() == {
            "available": False, "items": [], "active_job": None,
        }
        setup.principal.global_id += 1
        result = await client.get("/admin/backups")
        assert result.status_code == 403


@pytest.mark.asyncio
async def test_job_requires_key_and_audit(setup):
    async with browser(setup) as client:
        for headers in ({}, {"Idempotency-Key": "bad"}):
            bad = await client.post(
                "/admin/backups/jobs", json={"kind": "full"},
                headers=headers,
            )
            assert bad.status_code == 422
        assert not setup.events
        result = await client.post(
            "/admin/backups/jobs", json={"kind": "full"},
            headers={"Idempotency-Key": JOB},
        )
        assert result.status_code == 200
        assert result.json()["id"] == JOB


@pytest.mark.asyncio
async def test_verified_single_use_ticket(setup):
    async with browser(setup) as client:
        response = await client.post(
            "/admin/backups/download-ticket",
            json={"backup_id": BACKUP},
            headers={"Idempotency-Key": KEY},
        )
        assert response.status_code == 200
        ticket = response.json()["ticket"]
        assert len(ticket) == 43
        assert "Access-Control-Allow-Origin" not in response.headers
        assert response.headers["Cache-Control"] == (
            "private, no-store"
        )
        duplicate = await client.post(
            "/admin/backups/download-ticket",
            json={"backup_id": BACKUP},
            headers={"Idempotency-Key": KEY},
        )
        assert duplicate.status_code == 409
        for _ in range(2):
            head = await client.head(
                "/admin/backups/export-download",
                params={"download_token": ticket},
                headers={"Origin": "https://web.telegram.org"},
            )
            assert head.status_code == 200
            assert head.content == b""
            assert head.headers["Content-Length"] == str(len(BYTES))
            assert head.headers["X-Checksum-SHA256"] == HASH
            assert head.headers["Access-Control-Allow-Origin"] == (
                "https://web.telegram.org"
            )
            assert head.headers["Content-Disposition"] == (
                f'attachment; filename="{BACKUP}"'
            )
        result = await client.get(
            "/admin/backups/export-download",
            params={"download_token": ticket},
            headers={"Origin": "https://web.telegram.org"},
        )
        assert result.content == BYTES
        assert result.headers["X-Checksum-SHA256"] == HASH
        assert result.headers["Access-Control-Allow-Origin"] == (
            "https://web.telegram.org"
        )
        assert result.headers["Content-Disposition"] == (
            f'attachment; filename="{BACKUP}"'
        )
        result = await client.get(
            "/admin/backups/export-download",
            params={"download_token": ticket},
        )
        assert result.status_code == 404
        assert "Access-Control-Allow-Origin" not in result.headers
        assert (await client.head(
            "/admin/backups/export-download",
            params={"download_token": ticket},
        )).status_code == 404


@pytest.mark.asyncio
async def test_ticket_fails_closed_on_artifact_header_mismatch(setup):
    setup.malformed = True
    async with browser(setup) as client:
        result = await client.post(
            "/admin/backups/download-ticket",
            json={"backup_id": BACKUP},
            headers={"Idempotency-Key": KEY},
        )
        assert result.status_code == 502


def test_expired_ticket(monkeypatch):
    registry = routes.TicketRegistry()
    item = routes.Artifact("/backup/backups/example/full", BACKUP, 1, HASH)
    monkeypatch.setattr(routes.time, "monotonic", lambda: 100.0)
    token = registry.issue(item)
    monkeypatch.setattr(routes.time, "monotonic", lambda: 221.0)
    with pytest.raises(routes.HTTPException) as exc:
        registry.redeem(token)
    assert exc.value.status_code == 404

@pytest.mark.asyncio
async def test_audit_failure_prevents_host_job(setup, monkeypatch):
    async def fail(*args, **kwargs):
        raise RuntimeError("synthetic audit failure")
    monkeypatch.setattr(routes.AdminLogger, "write", fail)
    async with browser(setup) as client:
        result = await client.post(
            "/admin/backups/jobs", json={"kind": "full"},
            headers={"Idempotency-Key": JOB},
        )
        assert result.status_code == 503
        assert not setup.events


@pytest.mark.asyncio
async def test_download_revalidates_verified_header(setup):
    async with browser(setup) as client:
        response = await client.post(
            "/admin/backups/download-ticket",
            json={"backup_id": BACKUP},
            headers={"Idempotency-Key": KEY},
        )
        assert response.status_code == 200
        setup.bad_digest = True
        result = await client.get(
            "/admin/backups/export-download",
            params={"download_token": response.json()["ticket"]},
        )
        assert result.status_code == 502
