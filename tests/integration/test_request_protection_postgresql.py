"""Real PostgreSQL checks for unchanged request-protection transaction boundaries."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from app.core import system_locks
from app.deps import db_ping, register_external_event_after_secret
from sqlalchemy import text

pytestmark = pytest.mark.asyncio


async def test_http_ttl_lock_rejects_duplicate_and_allows_expired(
    db_session, integration_session_factory, monkeypatch,
):
    gid = int((await db_session.execute(text(
        "INSERT INTO efhc_core.users DEFAULT VALUES RETURNING global_id"
    ))).scalar_one())
    await db_session.commit()
    monkeypatch.setattr(system_locks, "get_session_factory", lambda: integration_session_factory)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(system_locks, "utcnow", lambda: start)
    args = dict(path="/api/exchange", global_id=gid, idempotency_key="same", ttl_sec=30)
    assert await system_locks._acquire_idempotency_ttl_lock(**args) is True
    assert await system_locks._acquire_idempotency_ttl_lock(**args) is False
    monkeypatch.setattr(system_locks, "utcnow", lambda: start + timedelta(seconds=31))
    assert await system_locks._acquire_idempotency_ttl_lock(**args) is True


async def test_rate_limit_slots_rollback_and_expiry(
    db_session, integration_session_factory, monkeypatch,
):
    gid = int((await db_session.execute(text(
        "INSERT INTO efhc_core.users DEFAULT VALUES RETURNING global_id"
    ))).scalar_one())
    await db_session.commit()
    monkeypatch.setattr(system_locks, "get_session_factory", lambda: integration_session_factory)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(system_locks, "utcnow", lambda: start)
    args = dict(global_id=gid, scope_path="/exchange", window_sec=60, max_requests=1)
    assert await system_locks._acquire_monetary_rate_limit_slot(**args) is True
    assert await system_locks._acquire_monetary_rate_limit_slot(**args) is False
    monkeypatch.setattr(system_locks, "utcnow", lambda: start + timedelta(seconds=61))
    assert await system_locks._acquire_monetary_rate_limit_slot(**args) is True


async def test_external_event_claim_remains_caller_owned(db_session):
    class Request:
        state = SimpleNamespace()
        async def body(self):
            return b"synthetic-event"

    request = Request()
    first = await register_external_event_after_secret("synthetic", request, db_session, x_event_id="event")
    assert first["is_duplicate"] is False
    assert (await register_external_event_after_secret("synthetic", request, db_session, x_event_id="event"))["is_duplicate"] is True
    await db_session.rollback()
    assert (await register_external_event_after_secret("synthetic", request, db_session, x_event_id="event"))["is_duplicate"] is False
    await db_session.rollback()
    assert await db_ping(db_session) == {"db": "ok"}
