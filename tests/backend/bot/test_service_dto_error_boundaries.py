"""Bot service DTO consumption and database failure propagation."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.bot.handlers import (
    ads_handlers, panels_handlers, profile_handlers, ranks_handlers,
    start_handlers, tasks_handlers,
)
from app.services.panels_service import PanelsSummary
from app.services.tasks_service import TaskItem, TasksPage
from app.services.bot_account_service import panel_generation_rate

pytestmark = pytest.mark.asyncio


def message():
    return SimpleNamespace(
        from_user=SimpleNamespace(id=10001, username="synthetic", full_name="Synthetic", language_code="en"),
        text="/start", answer=AsyncMock(),
    )


def user():
    return SimpleNamespace(global_id=70001, is_vip=False,
                           available_kwh=Decimal("1"), total_generated_kwh=Decimal("2"))


@pytest.mark.parametrize("module,handler", [
    (start_handlers, "cmd_start"), (profile_handlers, "cmd_profile"),
    (panels_handlers, "cmd_panels"),
])
async def test_panel_summary_consumers_read_actual_dataclass(monkeypatch, module, handler):
    monkeypatch.setattr(module, "get_user_by_telegram_subject", AsyncMock(return_value=user()))
    monkeypatch.setattr(module, "panels_summary", AsyncMock(return_value=PanelsSummary(3, Decimal("2"), None)))
    if module is start_handlers:
        monkeypatch.setattr(module, "onboard_user_at_first_creation_in_transaction", AsyncMock())
    # Inspect exact template data without locale-dependent formatting.
    monkeypatch.setattr(module, "t", lambda key, **kw: str(kw))
    m = message()
    await getattr(module, handler)(m, db=AsyncMock())
    body = m.answer.await_args_list[0].args[0]
    assert "'panels': '3'" in body or "'count': '3'" in body
    if module is panels_handlers:
        assert "0.00002076" in body


@pytest.mark.parametrize("vip,expected", [(False, "0.00002076"), (True, "0.00002223")])
async def test_panel_rate_matches_canonical_generation(vip, expected):
    assert panel_generation_rate(3, is_vip=vip) == Decimal(expected)


async def test_tasks_consumes_page_and_item_dataclasses(monkeypatch):
    monkeypatch.setattr(tasks_handlers, "get_user_by_telegram_subject", AsyncMock(return_value=user()))
    item = TaskItem("synthetic", "Synthetic task", None, Decimal("1.25"), False, "available")
    monkeypatch.setattr(tasks_handlers, "list_available_tasks", AsyncMock(return_value=TasksPage([item], None)))
    m = message()
    await tasks_handlers.cmd_tasks(m, db=AsyncMock())
    assert "Synthetic task" in m.answer.await_args.args[0]
    assert "1.25000000" in m.answer.await_args.args[0]


@pytest.mark.parametrize("module,handler,callee", [
    (start_handlers, "cmd_start", "panels_summary"),
    (tasks_handlers, "cmd_tasks", "list_available_tasks"),
    (ranks_handlers, "cmd_ranks", "get_user_rank_and_top"),
    (ads_handlers, "cmd_ads", "load_provider_config"),
])
async def test_database_failure_reaches_webhook_rollback_owner(monkeypatch, module, handler, callee):
    if module is not ads_handlers:
        monkeypatch.setattr(module, "get_user_by_telegram_subject", AsyncMock(return_value=user()))
    if module is start_handlers:
        monkeypatch.setattr(module, "onboard_user_at_first_creation_in_transaction", AsyncMock())
    monkeypatch.setattr(module, callee, AsyncMock(side_effect=SQLAlchemyError("synthetic failure")))
    m = message()
    with pytest.raises(SQLAlchemyError, match="synthetic failure"):
        await getattr(module, handler)(m, db=AsyncMock())
    m.answer.assert_not_awaited()
