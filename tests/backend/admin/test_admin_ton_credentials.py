"""No actual secrets or upstream calls in credential rotation tests."""
from contextlib import asynccontextmanager
from datetime import UTC, datetime
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.core import ton_provider_credentials as core
from app.core.logging_core import RedactingFilter, remember_runtime_secret
from app.crud import ton_provider_credentials_crud as crud
from app.deps import get_db, require_admin, require_admin_write
from app.routes.admin_ton_credentials_routes import router
from app.services.admin import admin_ton_credentials_service as svc


@pytest.fixture
def settings(monkeypatch):
    result = SimpleNamespace(
        TON_PROVIDER_SECRETS_ENCRYPTION_KEY=Fernet.generate_key().decode(),
        ADS_SECRETS_ENCRYPTION_KEY=Fernet.generate_key().decode(),
        SECRET_KEY="independent-auth-fixture",
        TON_API_KEY="synthetic-env-tonapi",
        TONCENTER_API_KEY="synthetic-env-toncenter",
    )
    monkeypatch.setattr(core, "get_settings", lambda: result)
    monkeypatch.setattr(crud, "read_health", AsyncMock(return_value=None))
    monkeypatch.setattr(crud, "write_health", AsyncMock())
    monkeypatch.setattr(crud, "lock_health", AsyncMock())
    return result


def test_encrypted_value_bound_to_exact_provider(settings):
    token = "synthetic-new-credential"
    cipher = core.encrypt_key("tonapi", token)
    assert token not in cipher
    assert core.decrypt_key("tonapi", cipher) == token
    with pytest.raises(core.TonCredentialError, match="DECRYPT_FAILED"):
        core.decrypt_key("toncenter", cipher)
    settings.TON_PROVIDER_SECRETS_ENCRYPTION_KEY = (
        settings.ADS_SECRETS_ENCRYPTION_KEY
    )
    with pytest.raises(core.TonCredentialError, match="NOT_INDEPENDENT"):
        core.encrypt_key("tonapi", token)


@pytest.mark.asyncio
async def test_env_fallback_only_without_override(settings, monkeypatch):
    db = AsyncMock()
    read = AsyncMock(return_value=None)
    monkeypatch.setattr(crud, "read_credential", read)
    current = await core.read_credential(db, "toncenter", present=True)
    assert current.api_key == settings.TONCENTER_API_KEY
    assert current.source == "env"
    now = datetime.now(UTC)
    read.return_value = (core.encrypt_key("toncenter", "synthetic-new"), now)
    current = await core.read_credential(db, "toncenter", present=True)
    assert current.api_key == "synthetic-new" and current.source == "override"
    settings.TON_PROVIDER_SECRETS_ENCRYPTION_KEY = ""
    with pytest.raises(core.TonCredentialError, match="MASTER_UNAVAILABLE"):
        await core.read_credential(db, "toncenter", present=True)


@pytest.mark.asyncio
async def test_preserves_existing_credential_when_connection_fails(
    settings, monkeypatch,
):
    db = AsyncMock()
    monkeypatch.setattr(crud, "storage_present", AsyncMock(return_value=True))
    write = AsyncMock()
    monkeypatch.setattr(crud, "replace_credential", write)
    probe = AsyncMock(return_value="access_error")
    monkeypatch.setattr(svc, "_probe", probe)
    with pytest.raises(core.TonCredentialError, match="CONNECTION_ACCESS_ERROR"):
        await svc.replace_key(db, "tonapi", "synthetic-rejected")
    write.assert_not_awaited()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_successful_rotation_only_writes_encrypted_candidate(
    settings, monkeypatch,
):
    db = AsyncMock()
    monkeypatch.setattr(crud, "storage_present", AsyncMock(return_value=True))
    now = datetime.now(UTC)
    write = AsyncMock(return_value=now)
    monkeypatch.setattr(crud, "replace_credential", write)
    probe = AsyncMock(return_value="working")
    monkeypatch.setattr(svc, "_probe", probe)
    token = "synthetic-new-key"
    result = await svc.replace_key(db, "toncenter", token)
    probe.assert_awaited_once_with("toncenter", token)
    _, provider, cipher = write.await_args.args
    assert provider == "toncenter" and token not in cipher
    assert core.decrypt_key("toncenter", cipher) == token
    db.commit.assert_awaited_once()
    assert result.configured is True and result.connected is True
    assert result.updated_at == now
    assert token not in result.model_dump_json()


@pytest.mark.asyncio
async def test_status_does_not_include_secret_or_probe_by_default(
    settings, monkeypatch,
):
    db = AsyncMock()
    monkeypatch.setattr(crud, "storage_present", AsyncMock(return_value=True))
    monkeypatch.setattr(crud, "read_credential", AsyncMock(return_value=None))
    probe = AsyncMock(return_value="working")
    monkeypatch.setattr(svc, "_probe", probe)
    result = await svc.read_status(db)
    probe.assert_not_awaited()
    assert result.tonapi.configured is True and result.tonapi.connected is None
    encoded = result.model_dump_json()
    assert settings.TON_API_KEY not in encoded
    assert settings.TONCENTER_API_KEY not in encoded
    assert "api_key" not in encoded


def test_redaction_includes_loaded_runtime_credentials(settings):
    token = "synthetic-live-access-key"
    remember_runtime_secret(token)
    record = logging.LogRecord("fixture", logging.WARNING, __file__, 1,
                               "provider error %s", (token,), None)
    assert RedactingFilter(settings).filter(record)
    assert token not in record.getMessage()


def test_route_body_failure_does_not_echo_candidate():
    app = FastAPI()
    app.include_router(router)
    def authorized():
        return object()
    app.dependency_overrides[get_db] = lambda: AsyncMock()
    app.dependency_overrides[require_admin_write] = authorized
    token = "synthetic-secret-in-malformed-payload"
    response = TestClient(app).put(
        "/admin/ton-credentials/tonapi",
        json={"api_key": token, "unexpected": token},
    )
    assert response.status_code == 400 and token not in response.text
    def forbidden():
        raise HTTPException(403, "OWNER_ONLY")
    app.dependency_overrides[require_admin] = forbidden
    app.dependency_overrides[require_admin_write] = forbidden
    client = TestClient(app)
    assert client.get("/admin/ton-credentials").status_code == 403
    assert client.put("/admin/ton-credentials/tonapi",
                      json={"api_key": token}).status_code == 403


@pytest.mark.asyncio
async def test_next_provider_resolution_reads_each_replacement(
    settings, monkeypatch,
):
    db = AsyncMock()
    entries = {}
    now = datetime.now(UTC)

    @asynccontextmanager
    async def db_session():
        yield db

    async def read(_db, provider):
        return entries.get(provider)

    async def write(_db, provider, ciphertext):
        entries[provider] = (ciphertext, now)
        return now

    monkeypatch.setattr(core, "db_session", db_session)
    monkeypatch.setattr(
        crud, "storage_present", AsyncMock(return_value=True),
    )
    monkeypatch.setattr(crud, "read_credential", read)
    monkeypatch.setattr(crud, "replace_credential", write)
    monkeypatch.setattr(svc, "_probe", AsyncMock(return_value="working"))
    assert await core.resolve_ton_provider_key("tonapi") == (
        settings.TON_API_KEY
    )
    assert await core.resolve_ton_provider_key("toncenter") == (
        settings.TONCENTER_API_KEY
    )
    await svc.replace_key(db, "tonapi", "synthetic-new-tonapi")
    assert await core.resolve_ton_provider_key("tonapi") == (
        "synthetic-new-tonapi"
    )
    assert await core.resolve_ton_provider_key("toncenter") == (
        settings.TONCENTER_API_KEY
    )
    await svc.replace_key(db, "toncenter", "synthetic-new-toncenter")
    assert await core.resolve_ton_provider_key("toncenter") == (
        "synthetic-new-toncenter"
    )
    assert await core.resolve_ton_provider_key("tonapi") == (
        "synthetic-new-tonapi"
    )
    assert all("synthetic-new" not in row[0] for row in entries.values())


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["tonapi", "toncenter"])
@pytest.mark.parametrize("code,state", [
    (401, "access_error"), (403, "access_error"), (429, "rate_limit"),
    (504, "timeout"), (503, "network_error"),
])
async def test_provider_status_classifies_actual_sdk_http_error(
    monkeypatch, provider, code, state,
):
    class UpstreamError(Exception):
        status = code

    @asynccontextmanager
    async def fake_reader(**kwargs):
        assert kwargs["api_key"] == "synthetic-probe"
        assert kwargs["network"] == "mainnet"
        yield SimpleNamespace(masterchain_head=AsyncMock(
            side_effect=UpstreamError("private response must not escape"),
        ))
    monkeypatch.setattr(svc, "open_tonapi_reader", fake_reader)
    monkeypatch.setattr(svc, "open_toncenter_reader", fake_reader)
    assert await svc._probe(provider, "synthetic-probe") == state
    assert await svc._probe(provider, "") == "not_configured"


@pytest.mark.asyncio
async def test_health_transition_is_deduplicated(settings, monkeypatch):
    db = AsyncMock()
    states = {}
    async def read(_db, provider):
        return states.get(provider)
    async def write(_db, provider, value):
        states[provider] = value
    monkeypatch.setattr(crud, "read_health", read)
    monkeypatch.setattr(crud, "write_health", write)
    notify = AsyncMock(return_value=7)
    monkeypatch.setattr(svc.AdminNotifier, "notify_generic", notify)
    from datetime import timedelta
    at = datetime.now(UTC)
    assert await svc._save_health(
        db, "tonapi", "opaque-revision", "access_error", at,
    ) == 7
    assert await svc._save_health(
        db, "tonapi", "opaque-revision", "access_error",
        at + timedelta(seconds=1),
    ) is None
    assert await svc._save_health(
        db, "tonapi", "opaque-revision", "working",
        at + timedelta(seconds=2),
    ) == 7
    assert notify.await_count == 2
    assert all(call.kwargs["send_telegram"] is False
               for call in notify.await_args_list)
    assert "opaque-revision" not in str(notify.await_args_list)
    assert svc._saved_state(states["tonapi"], "another-key") == (
        "unchecked", None,
    )
    assert svc._saved_state(states["tonapi"], "opaque-revision")[0] == (
        "working"
    )


@pytest.mark.asyncio
async def test_failed_slot_claim_prevents_second_probe(monkeypatch):
    db = AsyncMock()

    @asynccontextmanager
    async def db_session():
        yield db
    monkeypatch.setattr(svc, "db_session", db_session)
    monkeypatch.setattr(crud, "admit_health_slot",
                        AsyncMock(side_effect=[True, False]))
    monkeypatch.setattr(crud, "storage_present", AsyncMock(return_value=True))
    credential = core.TonCredential("fixture-key", "env")
    monkeypatch.setattr(svc, "_resolve", AsyncMock(return_value=credential))
    probe = AsyncMock(return_value="working")
    monkeypatch.setattr(svc, "_probe", probe)
    monkeypatch.setattr(svc, "_record_checked", AsyncMock(return_value=True))
    await svc.check_failed_provider_slot("toncenter", 2700)
    await svc.check_failed_provider_slot("toncenter", 2700)
    probe.assert_awaited_once_with("toncenter", "fixture-key")


@pytest.mark.asyncio
async def test_owner_telegram_delivery_is_disabled_outside_release(monkeypatch):
    from app.services.admin import admin_notifications as notification
    monkeypatch.setattr(notification, "get_settings",
                        lambda: SimpleNamespace(env_normalized="ci"))
    send = AsyncMock()
    monkeypatch.setattr(notification, "_send_telegram_message", send)
    await notification.AdminNotifier.send_owner_telegram_after_commit(
        notification_id=1, event="TEST", message="safe",
    )
    send.assert_not_awaited()


@pytest.mark.asyncio
async def test_shared_cooldown_reports_actual_rate_limit_timestamp(monkeypatch):
    from app.core.ton_request_admission import ProviderCooldownActive
    prior = ProviderCooldownActive(1798819200000)
    monkeypatch.setattr(svc, "_probe", AsyncMock(side_effect=prior))
    state, checked_at = await svc._checked_probe("tonapi", "fixture-key")
    assert state == "rate_limit"
    assert checked_at == prior.observed_at
