"""Real aiogram routing for the retained Telegram entry commands."""
from datetime import datetime, timezone
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import SendAnimation
from aiogram.types import Chat, FSInputFile, Message, MessageEntity, User
from app.bot import bot as runtime, keyboards
from app.bot.handlers import start_handlers
from app.identity.telegram_profile import TelegramProfileFields
from app.identity import telegram_referral_invite

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("command,handler_name", [
    ("/start", "cmd_start"), ("/faq", "cmd_faq"),
    ("/help", None), ("/webapp", None), ("/admin", None), ("/health", None),
    ("/withdraw", None), ("/referrals", None), ("/subscribe", None),
    ("unknown plain text", None),
])
async def test_dispatcher_routes_only_entry_commands(monkeypatch, command, handler_name):
    dp = runtime.get_dispatcher()
    spies = {}
    for handler in start_handlers.router.message.handlers:
        spy = AsyncMock()
        spies[handler.callback.__name__] = spy
        monkeypatch.setattr(handler, "callback", spy)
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
        for name, spy in spies.items():
            if name == handler_name:
                spy.assert_awaited_once()
            else:
                spy.assert_not_awaited()
        assert dp.sub_routers == [start_handlers.router]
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


@pytest.mark.parametrize("base", ["https://example.test/efhc", "https://example.test/efhc/"])
async def test_entry_keyboard_only_start_and_faq(monkeypatch, base):
    monkeypatch.setattr(keyboards, "settings", SimpleNamespace(WEBAPP_URL=base))
    root = base.rstrip("/")
    entry = keyboards.kb_start_entry().inline_keyboard
    assert [[(b.text, b.web_app.url) for b in row] for row in entry] == [
        [("Start Generation", root + "/")], [("FAQ", root + "/faq")],
    ]
    faq = keyboards.kb_faq_entry().inline_keyboard
    assert [[(b.text, b.web_app.url) for b in row] for row in faq] == [
        [("FAQ", root + "/faq")],
    ]


async def test_entry_keyboard_without_configured_url(monkeypatch):
    monkeypatch.setattr(keyboards, "settings", SimpleNamespace(WEBAPP_URL=""))
    assert keyboards.kb_start_entry().inline_keyboard == []
    assert keyboards.kb_faq_entry().inline_keyboard == []


@pytest.mark.parametrize("chat_type, chat_id, expected_start", [("private", 10001, "ref_SAMPLE"), ("group", -100, None), ("private", 10002, None)])
async def test_start_displays_canonical_banner_and_entry_keyboard(monkeypatch, chat_type, chat_id, expected_start):
    monkeypatch.setattr(start_handlers, "get_settings", lambda: SimpleNamespace(env_normalized="local"))
    monkeypatch.setattr(keyboards, "settings", SimpleNamespace(WEBAPP_URL="https://example.test/efhc"))
    onboard = AsyncMock()
    monkeypatch.setattr(start_handlers, "onboard_user_at_first_creation_in_transaction", onboard)
    message = SimpleNamespace(from_user=SimpleNamespace(id=10001, username="synthetic", first_name="Synthetic", last_name="Tester"),
                              text="/start ref_SAMPLE", chat=SimpleNamespace(type=chat_type, id=chat_id),
                              answer_animation=AsyncMock(), answer=AsyncMock())
    db = AsyncMock()
    await start_handlers.cmd_start(message, db)
    onboard.assert_awaited_once_with(
        db, tg_id=10001, username="Synthetic Tester", start_param=expected_start,
        telegram_profile=TelegramProfileFields("Synthetic", "Tester", "synthetic"),
    )
    message.answer_animation.assert_awaited_once()
    kwargs = message.answer_animation.await_args.kwargs
    assert isinstance(kwargs["animation"], FSInputFile)
    assert kwargs["animation"].path == start_handlers.DAILY_REPORT_ANIMATION
    assert (kwargs["duration"], kwargs["width"], kwargs["height"]) == (6, 1200, 628)
    banner = start_handlers.DAILY_REPORT_ANIMATION.read_bytes()
    assert sha256(banner).hexdigest() == "93be8ef438e912b21a040a8193887e339a1cf8e777fe6dc731b40e357aaa0f69"
    expected_buttons = [["Start Generation"], ["FAQ"]]
    if chat_type == "private" and chat_id == 10001:
        expected_buttons.append(["Referral link"])
    assert [[button.text for button in row] for row in kwargs["reply_markup"].inline_keyboard] == expected_buttons
    if chat_type == "private" and chat_id == 10001:
        assert kwargs["reply_markup"].inline_keyboard[2][0].callback_data == "efhc:referral_invite"
    message.answer.assert_not_awaited()

def _welcome_message(side_effect=None):
    return SimpleNamespace(
        from_user=SimpleNamespace(
            id=10001, username="synthetic",
            first_name="Synthetic", last_name="Tester",
        ),
        text="/start", chat=SimpleNamespace(type="private", id=10001),
        answer_animation=AsyncMock(side_effect=side_effect),
    )


async def test_release_welcome_uses_same_hosted_mp4_as_referral(monkeypatch):
    config = SimpleNamespace(
        env_normalized="prod", FRONTEND_URL="https://efhc.link",
        WEBAPP_URL="https://efhc.link/app", APP_URL="https://efhc.link",
    )
    monkeypatch.setattr(start_handlers, "get_settings", lambda: config)
    monkeypatch.setattr(telegram_referral_invite, "get_settings", lambda: config)
    monkeypatch.setattr(keyboards, "settings", config)
    onboard = AsyncMock()
    monkeypatch.setattr(start_handlers, "onboard_user_at_first_creation_in_transaction", onboard)
    message = _welcome_message()
    await start_handlers.cmd_start(message, AsyncMock())
    onboard.assert_awaited_once()
    message.answer_animation.assert_awaited_once()
    payload = message.answer_animation.await_args.kwargs
    assert payload["animation"] == "https://efhc.link/assets/referral-invite/efhc-daily-earth.mp4"
    assert (payload["duration"], payload["width"], payload["height"]) == (6, 1200, 628)
    assert payload["reply_markup"].inline_keyboard[0][0].text == "Start Generation"
    invite = start_handlers.inline_invitation("en", "https://t.me/efhc_bot?start=ref_SAMPLE")
    assert invite.mpeg4_url == payload["animation"]


async def test_release_welcome_has_only_definite_media_rejection_fallback(monkeypatch):
    monkeypatch.setattr(start_handlers, "_start_animation_source", lambda: "https://efhc.link/asset.mp4")
    monkeypatch.setattr(keyboards, "settings", SimpleNamespace(WEBAPP_URL="https://efhc.link"))
    monkeypatch.setattr(start_handlers, "onboard_user_at_first_creation_in_transaction", AsyncMock())
    method = SendAnimation(chat_id=10001, animation="https://efhc.link/asset.mp4")
    message = _welcome_message([
        TelegramBadRequest(method=method, message="Bad Request: failed to get HTTP URL content"),
        None,
    ])
    await start_handlers.cmd_start(message, AsyncMock())
    assert message.answer_animation.await_count == 2
    first, second = message.answer_animation.await_args_list
    assert isinstance(first.kwargs["animation"], str)
    assert isinstance(second.kwargs["animation"], FSInputFile)
    assert second.kwargs["animation"].path == start_handlers.DAILY_REPORT_ANIMATION
    assert second.kwargs["reply_markup"] is first.kwargs["reply_markup"]

    uncertain = _welcome_message(TelegramNetworkError(method=method, message="timeout"))
    with pytest.raises(TelegramNetworkError):
        await start_handlers.cmd_start(uncertain, AsyncMock())
    uncertain.answer_animation.assert_awaited_once()

    rejected_button = _welcome_message(TelegramBadRequest(method=method, message="BUTTON_URL_INVALID"))
    with pytest.raises(TelegramBadRequest):
        await start_handlers.cmd_start(rejected_button, AsyncMock())
    rejected_button.answer_animation.assert_awaited_once()
