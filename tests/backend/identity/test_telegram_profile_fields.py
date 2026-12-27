from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.identity.telegram_init_data import resolve_verified_profile_name
from app.identity.telegram_profile import TelegramProfileFields, apply_telegram_display, fetch_verified_telegram_profile
from app.schemas.profile_avatar_api_schemas import ProfileUsernameUpdate


@pytest.mark.asyncio
async def test_verified_telegram_source_and_fields_refresh():
    chat = SimpleNamespace(id=1234, type="private", first_name="Ada", last_name="Lovelace", username="ada_tg")
    bot = SimpleNamespace(get_chat=AsyncMock(return_value=chat))
    verified = await fetch_verified_telegram_profile(bot, "1234")
    assert verified is not None
    bot.get_chat.assert_awaited_once_with(1234)
    now = datetime.now(UTC)
    assert verified.metadata({"avatar_url": "preserved"}, now) == {
        "avatar_url": "preserved", "first_name": "Ada", "last_name": "Lovelace",
        "username": "ada_tg", "telegram_profile_observed_at": now.isoformat(),
    }
    assert resolve_verified_profile_name({"first_name": "Ada", "last_name": "Lovelace", "username": "ada_tg"}) == "Ada Lovelace"
    assert resolve_verified_profile_name({"username": "ada_tg"}) is None
    chat.id = 9999
    assert await fetch_verified_telegram_profile(bot, "1234") is None
    chat.id, chat.type = 1234, "group"
    assert await fetch_verified_telegram_profile(bot, "1234") is None
    chat.type, chat.username, chat.last_name = "private", None, None
    refreshed = await fetch_verified_telegram_profile(bot, "1234")
    assert refreshed is not None and refreshed.display_name == "Ada"
    meta = refreshed.metadata(verified.metadata({}, now), now)
    assert meta["username"] is None and meta["last_name"] is None


def test_display_name_legacy_exact_login_and_manual_precedence():
    profile = TelegramProfileFields("Ada", "Lovelace", "ada_tg")
    for original in ("ada_tg", "@ada_tg", "ADA_TG"):
        user = SimpleNamespace(username=original, meta={"financial_marker": 1})
        apply_telegram_display(user, profile)
        assert user.username == "Ada Lovelace"
        assert user.meta == {"financial_marker": 1, "profile_first_name": "Ada",
                             "profile_last_name": "Lovelace", "profile_name_source": "telegram"}
        apply_telegram_display(user, TelegramProfileFields("Ada", "Byron", "new_login"))
        assert user.username == "Ada Byron"
    legacy = SimpleNamespace(username="Custom Name", meta={"financial_marker": 1})
    apply_telegram_display(legacy, profile)
    assert legacy.username == "Custom Name" and legacy.meta["profile_name_source"] == "legacy"
    manual = SimpleNamespace(username="@ada_tg", meta={"profile_name_source": "manual"})
    apply_telegram_display(manual, profile)
    assert manual.username == "@ada_tg" and manual.meta == {"profile_name_source": "manual"}
    new = SimpleNamespace(username="Ada Lovelace", meta={})
    apply_telegram_display(new, profile, fresh=True)
    assert new.meta["profile_name_source"] == "telegram"
    request = ProfileUsernameUpdate(first_name="Ada", last_name="Byron")
    assert request.username is None
    with pytest.raises(ValidationError):
        ProfileUsernameUpdate.model_validate({"first_name": "Ada", "telegram_username": "other"})
    with pytest.raises(ValidationError):
        ProfileUsernameUpdate(username="login", first_name="Ada")
