"""Isolated PostgreSQL control and audit; no Telegram calls."""
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from app.core.daily_report_control import SETTING_KEY, next_period_end
from app.services import daily_report_control as service
from sqlalchemy import text


@pytest.mark.asyncio
async def test_daily_report_toggle_is_durable_future_only(
    db_session, monkeypatch,
):
    monkeypatch.setenv("EFHC_DAILY_REPORT_DELIVERY_ENABLED", "false")
    monkeypatch.delenv("EFHC_DEMO_ENABLED", raising=False)
    gid = int((await db_session.execute(text(
        "INSERT INTO efhc_core.users (meta) "
        "VALUES ('{}') RETURNING global_id"
    ))).scalar_one())
    admin_id = int((await db_session.execute(text(
        "INSERT INTO efhc_admin.admin_whitelist (global_id) "
        "VALUES (:gid) RETURNING id"
    ), {"gid": gid})).scalar_one())
    before = await service.read_control(db_session)
    assert not before.enabled
    enabled = await service.configure_control(
        db_session, enabled=True, actor_global_id=gid,
        admin_id=admin_id,
    )
    assert enabled.enabled and enabled.start_period is not None
    assert enabled.start_period == next_period_end(datetime.now(UTC))
    same = await service.configure_control(
        db_session, enabled=True, actor_global_id=gid,
        admin_id=admin_id,
    )
    assert same == enabled
    assert await service.read_control(db_session) == enabled

    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(service, "get_session_factory", lambda: session)
    monkeypatch.setattr(
        service, "get_settings",
        lambda: SimpleNamespace(env_normalized="prod"),
    )
    assert not await service.mass_delivery_allowed(
        enabled.start_period - timedelta(days=1)
    )
    assert await service.mass_delivery_allowed(enabled.start_period)
    disabled = await service.configure_control(
        db_session, enabled=False, actor_global_id=gid,
        admin_id=admin_id,
    )
    assert not disabled.enabled
    assert not await service.mass_delivery_allowed(enabled.start_period)
    result = await db_session.execute(text(
        "SELECT value FROM efhc_core.app_settings WHERE key=:key"
    ), {"key": SETTING_KEY})
    assert result.scalar_one() == "off"
    result = await db_session.execute(text(
        "SELECT count(*) FROM efhc_admin.admin_action_log "
        "WHERE actor_global_id=:gid "
        "AND action='daily_report_delivery_control'"
    ), {"gid": gid})
    assert result.scalar_one() == 2
