"""Real canonical backup HTTP flow with isolated synthetic TEST broker."""
from __future__ import annotations

import ast
import hashlib
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from app.core import config_core
from app.deps import get_db, require_admin
from app.routes import admin_backup_routes as routes
from app.services.admin.admin_rbac import EFHC_SUPERADMIN_GLOBAL_ID
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from demo_backend import backup_demo
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

JOB = "12345678-1234-4234-8234-123456789abc"
FULL_KEY = "22222222-2222-4222-8222-222222222222"
DB_KEY = "33333333-3333-4333-8333-333333333333"
PAGES_ORIGIN = "https://gly-efhc.github.io"


def _actual_demo_cors_kwargs():
    """Exercise exact TEST wrapper configuration through real CORSMiddleware.

    ASGITransport returns raw headers, unlike browser fetch. The assertions
    below explicitly verify the response exposure contract for JS.
    """
    source = Path(__file__).resolve().parents[3] / "environments/test/demo_backend/asgi.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    call = next(node for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_middleware"
                and node.args and isinstance(node.args[0], ast.Name)
                and node.args[0].id == "CORSMiddleware")
    literal_names = {"allow_methods", "allow_headers", "allow_credentials", "expose_headers"}
    kwargs = {item.arg: ast.literal_eval(item.value) for item in call.keywords
              if item.arg in literal_names}
    assert set(kwargs) == literal_names
    assert "*" not in kwargs["expose_headers"]
    return {"allow_origins": [PAGES_ORIGIN], **kwargs}



@pytest.fixture
def demo_app(monkeypatch):
    monkeypatch.setattr(routes, "_demo_broker_factory", None)
    monkeypatch.setattr(routes, "_tickets", routes.TicketRegistry())
    monkeypatch.setattr(routes, "_browser_tickets", routes.BrowserTicketRegistry())
    monkeypatch.setattr(config_core, "get_settings", lambda: SimpleNamespace(
        env_normalized="local",
    ))
    monkeypatch.setenv("EFHC_DEMO_ENABLED", "1")
    backup_demo.install_backup_demo()
    audit = AsyncMock()
    monkeypatch.setattr(routes.AdminLogger, "write", audit)
    db = SimpleNamespace(commit=AsyncMock())
    principal = SimpleNamespace(
        id=36, admin_id=36, role="SuperAdmin",
        global_id=EFHC_SUPERADMIN_GLOBAL_ID,
    )
    app = FastAPI()
    app.include_router(routes.router, prefix="/api")
    app.add_middleware(CORSMiddleware, **_actual_demo_cors_kwargs())
    app.dependency_overrides[require_admin] = lambda: principal
    app.dependency_overrides[get_db] = lambda: db
    return app, principal, audit, db


async def _download_once(client, target, key, expected_name, kind):
    base = "/api/admin/backups"
    ticket = await client.post(
        base + "/download-ticket", json=target,
        headers={"Idempotency-Key": key, "Origin": PAGES_ORIGIN},
    )
    assert ticket.status_code == 200, ticket.text
    grant = ticket.json()
    assert ticket.headers["Access-Control-Allow-Origin"] == PAGES_ORIGIN
    assert ticket.headers["Access-Control-Allow-Credentials"] == "true"
    exposed = {item.strip().lower() for item in
               ticket.headers.get("Access-Control-Expose-Headers", "").split(",")}
    # This is the browser Fetch response-header visibility contract required
    # by backup.tsx; a raw HTTP header alone cannot pass this assertion.
    assert "x-efhc-backup-demo" in exposed
    assert "*" not in exposed
    assert ticket.headers["X-EFHC-Backup-Demo"] == "1"
    assert grant["filename"] == expected_name and "DEMO" in expected_name
    params = {"download_token": grant["ticket"]}
    for _ in range(2):
        head = await client.head(
            base + "/export-download", params=params,
            headers={"Origin": "https://web.telegram.org"},
        )
        assert head.status_code == 200 and head.content == b""
        assert head.headers["Content-Length"] == str(grant["size_bytes"])
        assert head.headers["X-Checksum-SHA256"] == grant["sha256"]
        assert head.headers["Content-Disposition"] == (
            f'attachment; filename="{expected_name}"'
        )
        assert head.headers["Access-Control-Allow-Origin"] == "https://web.telegram.org"
    download = await client.get(base + "/export-download", params=params,
                                headers={"Origin": "https://web.telegram.org"})
    assert download.status_code == 200
    assert download.headers["Access-Control-Allow-Origin"] == "https://web.telegram.org"
    assert len(download.content) == grant["size_bytes"]
    assert hashlib.sha256(download.content).hexdigest() == grant["sha256"]
    assert download.headers["X-EFHC-Backup-Demo"] == "1"
    assert download.content.startswith(backup_demo._MAGIC)
    prefix = len(backup_demo._MAGIC)
    nonce, ciphertext = download.content[prefix:prefix+12], download.content[prefix+12:]
    raw = AESGCM(backup_demo._PUBLIC_KEY).decrypt(nonce, ciphertext, backup_demo._MAGIC)
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
        manifest_file = archive.extractfile("DEMO-manifest.json")
        assert manifest_file is not None
        manifest = json.loads(manifest_file.read())
        assert manifest == {
            "format": "EFHC-DEMO-DOWNLOAD-ONLY", "kind": kind,
            "restorable": False, "data": "synthetic",
        }
    assert (await client.get(base + "/export-download", params=params)).status_code == 404
    assert (await client.head(base + "/export-download", params=params)).status_code == 404


@pytest.mark.asyncio
async def test_demo_full_and_db_use_real_owner_ticket_stream(demo_app):
    app, principal, audit, db = demo_app
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://fixture",
    ) as client:
        preflight = {"Origin": PAGES_ORIGIN,
                     "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "authorization,content-type,idempotency-key"}
        path = "/api/admin/backups/download-ticket"
        allowed = await client.options(path, headers=preflight)
        assert allowed.status_code == 200
        assert allowed.headers["Access-Control-Allow-Origin"] == PAGES_ORIGIN
        for rejected_origin in ("https://untrusted.invalid", "https://web.telegram.org"):
            blocked = await client.options(path, headers={**preflight, "Origin": rejected_origin})
            assert blocked.status_code == 400
            assert "Access-Control-Allow-Origin" not in blocked.headers
        listed = await client.get("/api/admin/backups")
        assert listed.status_code == 200
        item = listed.json()["items"][0]
        assert "-DEMO" in item["id"]
        await _download_once(
            client, {"backup_id": item["id"]}, FULL_KEY, item["id"], "full",
        )
        ready = await client.post(
            "/api/admin/backups/jobs", json={"kind": "database", "backup_id": item["id"]},
            headers={"Idempotency-Key": JOB},
        )
        assert ready.status_code == 200, ready.text
        assert ready.json()["state"] == "ready"
        await _download_once(
            client, {"job_id": JOB}, DB_KEY,
            f"efhc-database-DEMO-{JOB}.tar.gz.enc", "database",
        )
        assert audit.await_count == 3 and db.commit.await_count == 3
        principal.global_id += 1
        assert (await client.get("/api/admin/backups")).status_code == 403
        denied = await client.post(
            "/api/admin/backups/download-ticket", json={"backup_id": item["id"]},
            headers={"Idempotency-Key": FULL_KEY},
        )
        assert denied.status_code == 403


def test_production_cannot_enable_demo_or_accept_demo_filename(monkeypatch):
    from pydantic import ValidationError

    monkeypatch.setattr(routes, "_demo_broker_factory", None)
    monkeypatch.setattr(config_core, "get_settings", lambda: SimpleNamespace(
        env_normalized="prod",
    ))
    monkeypatch.setenv("EFHC_DEMO_ENABLED", "1")
    with pytest.raises(RuntimeError, match="BACKUP_DEMO_INSTALL_FORBIDDEN"):
        backup_demo.install_backup_demo()
    job = {
        "id": JOB, "kind": "database", "state": "ready",
        "backup_id": "efhc-recovery-20270101T010000Z-DEMO12345678.tar.gz.enc",
        "size_bytes": 1, "sha256": "a"*64, "error_code": None,
        "filename": f"efhc-database-DEMO-{JOB}.tar.gz.enc",
    }
    with pytest.raises(ValidationError):
        routes.BackupJob.model_validate(job)
    job["filename"] = f"efhc-database-{JOB}.tar.gz.enc"
    assert routes.BackupJob.model_validate(job).filename == job["filename"]

def test_demo_browser_exception_is_exact_and_does_not_bypass_owner_mint():
    source = Path(__file__).resolve().parents[3] / "environments/test/demo_backend/asgi.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    middleware = next(node for node in ast.walk(tree)
                      if isinstance(node, ast.AsyncFunctionDef)
                      and node.name == "demo_isolation")
    assigned = {}
    for node in middleware.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            assigned[node.targets[0].id] = node.value
    check = compile(ast.Expression(assigned["backup_browser_handoff"]), "<handoff>", "eval")
    origin_check = compile(ast.Expression(assigned["backup_browser_origin"]), "<origin>", "eval")
    for method, path, expected in (
        ("GET", "/api/backup-delivery/browser", True),
        ("POST", "/api/backup-delivery/browser-download", True),
        ("POST", "/api/admin/backups/browser-grant", False),
        ("GET", "/api/admin/backups", False),
        ("POST", "/api/admin/backups/jobs", False),
        ("GET", "/api/backup-delivery/browser-download", False),
    ):
        assert eval(check, {"method": method, "path": path}) is expected
    request = SimpleNamespace(url=SimpleNamespace(netloc="fixture", scheme="https"))
    assert eval(origin_check, {"request": request, "origin": "https://fixture"})
    assert not eval(origin_check, {"request": request, "origin": "https://foreign.invalid"})
    public = assigned["public"]
    assert any(isinstance(node, ast.Name) and node.id == "backup_browser_handoff"
               for node in ast.walk(public))


@pytest.mark.asyncio
async def test_demo_both_browser_downloads_keep_marker_and_hash(demo_app):
    app, principal, audit, db = demo_app
    base = "/api/admin/backups"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://fixture",
    ) as client:
        listed = await client.get(base)
        item = listed.json()["items"][0]
        job = await client.post(base + "/jobs", json={"kind": "database", "backup_id": item["id"]},
                                headers={"Idempotency-Key": JOB})
        assert job.status_code == 200
        for target, key, name in (
            ({"backup_id": item["id"]}, FULL_KEY, item["id"]),
            ({"job_id": JOB}, DB_KEY, f"efhc-database-DEMO-{JOB}.tar.gz.enc"),
        ):
            grant = await client.post(base + "/browser-grant",
                                      json={**target, "browser_origin": "https://fixture"},
                                      headers={"Origin": PAGES_ORIGIN, "Idempotency-Key": key})
            assert grant.status_code == 200, grant.text
            assert grant.headers["X-EFHC-Backup-Demo"] == "1"
            assert "x-efhc-backup-demo" in grant.headers["Access-Control-Expose-Headers"].lower()
            data = grant.json()
            assert data["filename"] == name
            form = {"code": data["ticket"]}
            headers = {"Origin": "https://fixture", "Sec-Fetch-Site": "same-origin"}
            downloaded = await client.post("/api/backup-delivery/browser-download", data=form, headers=headers)
            assert downloaded.status_code == 200, downloaded.text
            assert downloaded.headers["X-EFHC-Backup-Demo"] == "1"
            assert downloaded.content.startswith(backup_demo._MAGIC)
            assert hashlib.sha256(downloaded.content).hexdigest() == data["sha256"]
            assert len(downloaded.content) == data["size_bytes"]
            assert downloaded.headers["Content-Disposition"] == f'attachment; filename="{name}"'
            assert (await client.post("/api/backup-delivery/browser-download", data=form, headers=headers)).status_code == 404
        assert audit.await_count == 3 and db.commit.await_count == 3


@pytest.mark.asyncio
async def test_drive_demo_reuses_worker_and_preserves_local_copy_flow(demo_app):
    app, principal, audit, db = demo_app
    base = "/api/admin/backups/google-drive"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://fixture") as client:
        first = await client.get(base, headers={"Origin": PAGES_ORIGIN})
        assert first.status_code == 200 and first.json()["state"] == "disconnected"
        assert first.headers["X-EFHC-Backup-Demo"] == "1"
        assert "x-efhc-backup-demo" in first.headers["Access-Control-Expose-Headers"].lower()
        principal.global_id += 1
        assert (await client.post(base + "/start")).status_code == 403
        principal.global_id = EFHC_SUPERADMIN_GLOBAL_ID
        start = await client.post(base + "/start")
        assert start.status_code == 200 and start.json() == {"authorization_url": None}
        pending = (await client.get(base)).json()
        assert pending["state"] == "awaiting_confirmation"
        assert pending["account"] == "backup-owner@example.invalid"
        assert pending["saved_copies"] == 0
        assert (await client.post(base + "/confirm", json={"confirmation_id": "X" * 43})).status_code == 409
        confirm = await client.post(base + "/confirm", json={"confirmation_id": pending["confirmation_id"]})
        assert confirm.status_code == 200 and confirm.json()["saved_copies"] == 1
        assert confirm.json()["last_sha256"]
        assert (await client.post(base + "/confirm", json={"confirmation_id": pending["confirmation_id"]})).status_code == 409
        created = await client.post("/api/admin/backups/jobs",
                                    json={"kind": "full", "backup_id": None},
                                    headers={"Idempotency-Key": FULL_KEY})
        assert created.status_code == 200 and created.json()["state"] == "ready"
        after = (await client.get(base)).json()
        assert after["saved_copies"] == 2
        disconnect = await client.post(base + "/disconnect")
        assert disconnect.status_code == 200 and disconnect.json()["state"] == "disconnected"
        assert disconnect.json()["saved_copies"] == 2
        assert "refresh" not in disconnect.text
        assert (await client.get("/api/backup-drive/oauth-callback?state=" + "X" * 43 + "&code=synthetic")).status_code == 400
