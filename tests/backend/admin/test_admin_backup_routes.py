"""Synthetic backup broker; tests never touch a database or VPS."""
import hashlib
import json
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
    monkeypatch.setattr(routes, "_demo_broker_factory", None)
    monkeypatch.setattr(routes, "_tickets", routes.TicketRegistry())
    monkeypatch.setattr(routes, "_browser_tickets", routes.BrowserTicketRegistry())
    monkeypatch.setattr(routes, "_drive_callback_attempts", {})
    principal = SimpleNamespace(
        id=36, admin_id=36, role="SuperAdmin",
        global_id=EFHC_SUPERADMIN_GLOBAL_ID,
    )
    state = SimpleNamespace(
        events=events, principal=principal,
        unavailable=False, malformed=False,
        bad_digest=False,
        drive_phase="disconnected",
        drive_state_used=False,
    )

    def handler(request):
        if state.unavailable:
            raise httpx.ConnectError("unavailable", request=request)
        path = request.url.path
        events.append((request.method, path))
        if path.startswith("/backup/drive/"):
            body = json.loads(request.content)
            command = path.rsplit("/", 1)[1]
            if command == "callback":
                if state.drive_state_used or body != {"state": "X" * 43, "code": "fixture-code"}:
                    return httpx.Response(409, json={"error_code": "DRIVE_STATE_REJECTED"})
                state.drive_state_used = True
                state.drive_phase = "awaiting_confirmation"
                return httpx.Response(200, json={"accepted": True})
            assert body["owner"] == str(EFHC_SUPERADMIN_GLOBAL_ID)
            if command == "start":
                assert events[-3:-1] == ["audit", "commit"]
                state.drive_phase = "authorizing"
                return httpx.Response(200, json={"authorization_url":
                    "https://accounts.google.com" + routes._DRIVE_AUTHORIZATION_PATH + "?state=" + "X" * 43})
            if command == "confirm":
                assert events[-3:-1] == ["audit", "commit"]
                if body["confirmation_id"] != "Y" * 43 or state.drive_phase != "awaiting_confirmation":
                    return httpx.Response(409, json={"error_code": "DRIVE_CONFIRMATION_REJECTED"})
                state.drive_phase = "connected"
            if command == "disconnect":
                assert events[-3:-1] == ["audit", "commit"]
                state.drive_phase = "disconnected"
            return httpx.Response(200, json={"state": state.drive_phase,
                "confirmation_id": "Y" * 43 if state.drive_phase == "awaiting_confirmation" else None})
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

@pytest.mark.asyncio
async def test_owner_browser_form_same_origin_exact_encrypted_bytes_and_one_use(setup, monkeypatch):
    from app.core import config_core
    from app.middleware.security_headers import SecurityHeadersMiddleware
    from app.core.system_locks import MonetaryIdempotencyMiddleware

    monkeypatch.setattr(config_core, "get_settings", lambda: SimpleNamespace(env_normalized="local"))
    setup.app.add_middleware(SecurityHeadersMiddleware)
    setup.app.add_middleware(MonetaryIdempotencyMiddleware)
    async with browser(setup) as client:
        path = "/admin/backups"
        page = await client.get("/backup-delivery/browser")
        assert page.status_code == 200
        assert 'method="post" action="browser-download"' in page.text
        assert "form-action 'self'" in page.headers["Content-Security-Policy"]
        assert page.headers["Cache-Control"] == "private, no-store"
        assert page.headers["Referrer-Policy"] == "no-referrer"
        assert (await client.get("/backup-delivery/browser?code=bad")).status_code == 400
        body = {"backup_id": BACKUP, "browser_origin": "http://fixture"}
        key = {"Idempotency-Key": KEY}
        setup.principal.global_id += 1
        assert (await client.post(path + "/browser-grant", json=body, headers=key)).status_code == 403
        setup.principal.global_id -= 1
        assert (await client.post(path + "/browser-grant", json={**body, "browser_origin": "https://foreign.invalid"}, headers=key)).status_code == 403
        grant = await client.post(path + "/browser-grant", json=body, headers=key)
        assert grant.status_code == 200, grant.text
        ticket = grant.json()["ticket"]
        assert len(ticket) == 43
        assert (await client.post(path + "/browser-grant", json=body, headers=key)).status_code == 409
        # The same code is not a legacy GET capability.
        assert (await client.get(path + "/export-download", params={"download_token": ticket})).status_code == 404
        for headers in ({}, {"Origin": "https://foreign.invalid"},
                        {"Origin": "http://fixture", "Sec-Fetch-Site": "cross-site"}):
            bad = await client.post("/backup-delivery/browser-download", data={"code": ticket}, headers=headers)
            assert bad.status_code == 403
            assert ticket not in bad.text
        exact = {"Origin": "http://fixture", "Sec-Fetch-Site": "same-origin"}
        assert (await client.post("/backup-delivery/browser-download?code=bad", data={"code": ticket}, headers=exact)).status_code == 403
        result = await client.post("/backup-delivery/browser-download", data={"code": ticket}, headers=exact)
        assert result.status_code == 200, result.text
        assert result.content == BYTES
        assert result.headers["X-Checksum-SHA256"] == HASH
        assert result.headers["Content-Disposition"] == f'attachment; filename="{BACKUP}"'
        assert "Access-Control-Allow-Origin" not in result.headers
        assert result.headers["Cache-Control"] == "private, no-store"
        assert (await client.post("/backup-delivery/browser-download", data={"code": ticket}, headers=exact)).status_code == 404


def test_browser_code_expiry_rate_and_atomic_redeem(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    registry = routes.BrowserTicketRegistry()
    item = routes.Artifact("/backup/backups/example/full", BACKUP, 1, HASH)
    monkeypatch.setattr(routes.time, "monotonic", lambda: 100.0)
    token = registry.issue(item, "https://example.invalid")
    def attempt(index):
        try:
            return registry.redeem_browser(token, "https://example.invalid", str(index))
        except routes.HTTPException:
            return None
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(attempt, range(8))).count(item) == 1
    another = registry.issue(item, "https://example.invalid")
    for _ in range(12):
        with pytest.raises(routes.HTTPException) as exc:
            registry.redeem_browser("x" * 43, "https://example.invalid", "blocked")
        assert exc.value.status_code == 404
    with pytest.raises(routes.HTTPException) as exc:
        registry.redeem_browser(another, "https://example.invalid", "blocked")
    assert exc.value.status_code == 429
    monkeypatch.setattr(routes.time, "monotonic", lambda: 701.0)
    with pytest.raises(routes.HTTPException) as exc:
        registry.redeem_browser(another, "https://example.invalid", "new")
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_drive_owner_routes_callback_no_auth_or_code_echo(setup):
    async with browser(setup) as client:
        base = "/admin/backups/google-drive"
        setup.principal.global_id += 1
        assert (await client.get(base)).status_code == 403
        assert (await client.post(base + "/start")).status_code == 403
        setup.principal.global_id = EFHC_SUPERADMIN_GLOBAL_ID
        status = await client.get(base)
        assert status.status_code == 200 and status.json()["state"] == "disconnected"
        assert (await client.post(base + "/start")).status_code == 200
        # Provider callback is intentionally not an Admin session grant.
        setup.principal.global_id += 1
        callback = await client.get("/backup-drive/oauth-callback",
                                    params={"state": "X" * 43, "code": "fixture-code"})
        assert callback.status_code == 200
        assert "fixture-code" not in callback.text and "X" * 43 not in callback.text
        assert "set-cookie" not in callback.headers
        assert callback.headers["Cache-Control"] == "private, no-store"
        assert callback.headers["Referrer-Policy"] == "no-referrer"
        assert (await client.get("/backup-drive/oauth-callback",
                                 params={"state": "X" * 43, "code": "fixture-code"})).status_code == 400
        assert (await client.post(base + "/confirm", json={"confirmation_id": "Y" * 43})).status_code == 403
        setup.principal.global_id = EFHC_SUPERADMIN_GLOBAL_ID
        assert (await client.post(base + "/confirm", json={"confirmation_id": "Z" * 43})).status_code == 409
        confirmed = await client.post(base + "/confirm", json={"confirmation_id": "Y" * 43})
        assert confirmed.status_code == 200 and confirmed.json()["state"] == "connected"
        assert (await client.post(base + "/disconnect")).json()["state"] == "disconnected"
        setup.unavailable = True
        assert (await client.get(base)).json()["state"] == "unavailable"
