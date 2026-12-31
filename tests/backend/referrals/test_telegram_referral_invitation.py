from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiogram
import pytest

from app.identity import telegram_referral_invite as invite
from app.identity.auth_provider import AuthProvider
from app.routes.auth_telegram_routes import TelegramInvitationRequest


@pytest.mark.asyncio
async def test_prepared_message_uses_authenticated_subject_and_existing_referral(monkeypatch):
    db = SimpleNamespace(commit=AsyncMock())
    context = SimpleNamespace(
        provider=AuthProvider.TELEGRAM, provider_subject="777777", global_id=123456,
    )
    monkeypatch.setattr(invite, "get_settings", lambda: SimpleNamespace(
        BOT_TOKEN="mock", BOT_USERNAME="ExampleInviteBot",
        WEBAPP_URL="https://example.test/app/",
        FRONTEND_URL="https://example.test/", APP_URL="",
    ))
    get_code = AsyncMock(return_value="ABCD1234")
    monkeypatch.setattr(invite, "read_referral_code", get_code)
    monkeypatch.setattr(invite, "build_referral_link", lambda code: (
        "https://t.me/ExampleInviteBot?start=ref_" + code
    ))
    prepare = AsyncMock(return_value=SimpleNamespace(
        id="prepared-example", expiration_date=datetime(2030, 1, 1, tzinfo=UTC),
    ))
    close = AsyncMock()
    monkeypatch.setattr(aiogram, "Bot", lambda token: SimpleNamespace(
        save_prepared_inline_message=prepare, session=SimpleNamespace(close=close),
    ))
    message_id, expires = await invite.prepare_telegram_referral_invite(
        db, context=context, locale="ru",
    )
    assert message_id == "prepared-example" and expires > 0
    get_code.assert_awaited_once_with(db, 123456)
    db.commit.assert_not_awaited()
    kwargs = prepare.await_args.kwargs
    assert kwargs["user_id"] == 777777
    assert kwargs["allow_user_chats"] and not kwargs["allow_bot_chats"]
    result = kwargs["result"]
    assert result.mpeg4_url == "https://example.test/assets/referral-invite/efhc-daily-earth.mp4"
    assert result.thumbnail_url == "https://example.test/assets/referral-invite/efhc-city-lights-thumb.jpg"
    button = result.reply_markup.inline_keyboard[0][0]
    assert button.text == "Начать генерацию"
    assert button.url == "https://t.me/ExampleInviteBot?start=ref_ABCD1234"
    assert "энергетическую империю" in result.caption
    close.assert_awaited_once()


@pytest.mark.asyncio
async def test_non_telegram_identity_and_untrusted_fields_fail_closed():
    db = SimpleNamespace(commit=AsyncMock())
    context = SimpleNamespace(provider=AuthProvider.TON, provider_subject="777777", global_id=123456)
    with pytest.raises(invite.ReferralInviteUnavailable):
        await invite.prepare_telegram_referral_invite(db, context=context, locale="en")
    db.commit.assert_not_awaited()
    with pytest.raises(ValueError):
        TelegramInvitationRequest(locale="en", user_id=777777, link="https://example.test/")


@pytest.mark.parametrize("webapp,frontend,expected", [
    ("https://example.test/app/", "", "https://example.test/app/"),
    ("https://example.test/efhc/", "https://example.test/efhc/", "https://example.test/efhc/"),
])
def test_invitation_media_root_preserves_test_base_path(monkeypatch, webapp, frontend, expected):
    monkeypatch.setattr(invite, "get_settings", lambda: SimpleNamespace(
        WEBAPP_URL=webapp, FRONTEND_URL=frontend, APP_URL="",
    ))
    assert invite._web_root() == expected
