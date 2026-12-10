"""Preserve canonical generation and webhook rollback boundaries."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import SQLAlchemyError
from app.bot.handlers import start_handlers
from app.services.bot_account_service import panel_generation_rate

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("vip,expected", [(False, "0.00002076"), (True, "0.00002223")])
async def test_panel_rate_matches_canonical_generation(vip, expected):
    assert panel_generation_rate(3, is_vip=vip) == Decimal(expected)


async def test_database_failure_reaches_webhook_rollback_owner(monkeypatch):
    monkeypatch.setattr(start_handlers, "onboard_user_at_first_creation_in_transaction",
                        AsyncMock(side_effect=SQLAlchemyError("synthetic failure")))
    m = SimpleNamespace(from_user=SimpleNamespace(id=10001, username="synthetic"),
                        text="/start", answer=AsyncMock(), answer_photo=AsyncMock())
    with pytest.raises(SQLAlchemyError, match="synthetic failure"):
        await start_handlers.cmd_start(m, db=AsyncMock())
    m.answer.assert_not_awaited()
    m.answer_photo.assert_not_awaited()
