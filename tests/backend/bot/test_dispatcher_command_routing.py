"""Real aiogram routing: the unfiltered help fallback must be last."""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.types import Chat, Message, MessageEntity, User

from app.bot import bot as runtime
from app.bot import middlewares
from app.bot.handlers import errors_handlers, health_handlers, start_handlers, webapp_handlers
from app.bot.handlers.admin import admin_main_handlers

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("command,router,handler_name", [
    ("/health", health_handlers.router, "cmd_health"),
    ("/start", start_handlers.router, "cmd_start"),
    ("/help", start_handlers.router, "cmd_help"),
    ("/webapp", webapp_handlers.router, "cmd_webapp"),
    ("/admin", admin_main_handlers.router, "handler"),
    ("unknown plain text", errors_handlers.router, "fallback"),
    ("/unknown", errors_handlers.router, "fallback"),
])
async def test_dispatcher_routes_specific_commands_before_fallback(
    monkeypatch, command, router, handler_name,
):
    dp = runtime.get_dispatcher()
    monkeypatch.setattr(middlewares, "settings", SimpleNamespace(
        REQUIRED_CHANNEL_ID=None, REQUIRED_CHANNEL_USERNAME=None,
    ))
    # Keep real aiogram filters and propagation, replace only terminal handlers
    # so no account writes, external API calls or Telegram messages occur.
    expected = next(h for h in router.message.handlers if h.callback.__name__ == handler_name)
    fallback = next(h for h in errors_handlers.router.message.handlers if h.callback.__name__ == "fallback")
    target = AsyncMock()
    monkeypatch.setattr(expected, "callback", target)
    fallback_spy = target if expected is fallback else AsyncMock()
    if expected is not fallback:
        monkeypatch.setattr(fallback, "callback", fallback_spy)

    message = Message(
        message_id=1, date=datetime.now(timezone.utc),
        chat=Chat(id=10001, type="private"),
        from_user=User(id=10001, is_bot=False, first_name="Synthetic"),
        text=command,
        entities=[MessageEntity(type="bot_command", offset=0, length=len(command))]
        if command.startswith("/") else None,
    )
    bot = Bot(token="123456:synthetic-token")
    try:
        await dp.propagate_event("message", message, bot=bot, db=AsyncMock())
        target.assert_awaited_once()
        if expected is not fallback:
            fallback_spy.assert_not_awaited()
        assert dp.sub_routers[-1] is errors_handlers.router
    finally:
        await bot.session.close()


async def test_get_bot_uses_locked_aiogram_constructor(monkeypatch):
    monkeypatch.setattr(runtime, "_bot", None)
    monkeypatch.setattr(runtime, "settings", SimpleNamespace(BOT_TOKEN="123456:synthetic-token"))
    bot = runtime.get_bot()
    try:
        assert bot.default.parse_mode == "HTML"
        assert runtime.get_bot() is bot
    finally:
        await bot.session.close()


async def test_get_bot_rejects_missing_token(monkeypatch):
    monkeypatch.setattr(runtime, "_bot", None)
    monkeypatch.setattr(runtime, "settings", SimpleNamespace(BOT_TOKEN=""))
    with pytest.raises(RuntimeError, match="BOT_TOKEN"):
        runtime.get_bot()
