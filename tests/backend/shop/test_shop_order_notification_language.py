"""Shop payment messages use the exact authenticated app preference."""
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock, Mock

import pytest

from app.schemas.notification_preferences_schemas import (
    NotificationLanguage,
)
from app.services import shop_order_notifications_service as shop


def test_all_application_notification_locales_have_shop_copy():
    languages = set(get_args(NotificationLanguage))
    assert len(languages) == 22
    assert set(shop.SHOP_NOTIFY_LANGS) == languages
    for kind in ("success", "error"):
        assert set(shop._SHOP_ORDER_TEXTS[kind]) == languages
        for language in languages:
            assert shop._normalize_shop_notify_lang(language) == language
            assert shop._shop_order_text(kind, language) == (
                shop._SHOP_ORDER_TEXTS[kind][language]
            )
    assert shop._shop_order_text("success", "pt-BR") != (
        shop._shop_order_text("success", "pt")
    )
    assert shop._normalize_shop_notify_lang("pt_BR") == "pt-BR"
    assert shop._normalize_shop_notify_lang("pt-PT") == "pt"
    assert shop._normalize_shop_notify_lang("ru-RU") == "ru"
    assert shop._normalize_shop_notify_lang("unknown") == "en"


@pytest.mark.asyncio
async def test_verified_order_uses_current_russian_not_old_english(
    monkeypatch,
):
    db = AsyncMock()
    row = {
        "id": 1, "global_id": 88, "status": "PAID_AUTO",
        "payment_error_log": None, "extra": {"lang": "en"},
    }
    rows = Mock()
    rows.mappings.return_value.all.return_value = [row]
    monkeypatch.setattr(
        shop.crud, "read_notification_candidates",
        AsyncMock(return_value=rows),
    )
    monkeypatch.setattr(
        shop, "resolve_telegram_notification_channel",
        AsyncMock(return_value=SimpleNamespace(tg_id=123)),
    )
    selected = AsyncMock(return_value="ru")
    monkeypatch.setattr(
        shop, "read_synced_notification_language", selected,
    )
    legacy = AsyncMock()
    monkeypatch.setattr(
        shop.crud, "read_notification_language_meta", legacy,
    )
    send = AsyncMock(return_value=True)
    mark = AsyncMock()
    monkeypatch.setattr(shop, "_send_message", send)
    monkeypatch.setattr(shop, "_store_notify_marks", mark)
    assert await shop.dispatch_shop_order_notifications(db) == {
        "sent_success": 1, "sent_error": 0, "skipped": 0,
    }
    selected.assert_awaited_once_with(db, global_id=88)
    legacy.assert_not_awaited()
    send.assert_awaited_once_with(
        tg_id=123,
        text_message=(
            "✅ Оплата подтверждена. Товар зачислен. "
            "Вернитесь в Telegram."
        ),
    )
    mark.assert_awaited_once_with(
        db, order_id=1, extra_json={"lang": "en"},
        status_mark="PAID_AUTO",
    )


@pytest.mark.asyncio
async def test_unsynced_choice_retains_legacy_fallback(monkeypatch):
    db = AsyncMock()
    monkeypatch.setattr(
        shop, "read_synced_notification_language",
        AsyncMock(return_value=None),
    )
    row = Mock()
    row.first.return_value = ({"language_code": "fil"},)
    legacy = AsyncMock(return_value=row)
    monkeypatch.setattr(
        shop.crud, "read_notification_language_meta", legacy,
    )
    assert await shop._get_user_shop_notify_lang(
        db, global_id=88, extra_json={"language_code": "vi"},
    ) == "vi"
    legacy.assert_not_awaited()
    assert await shop._get_user_shop_notify_lang(
        db, global_id=88, extra_json={},
    ) == "fil"
    legacy.assert_awaited_once_with(db, {"global_id": 88})
