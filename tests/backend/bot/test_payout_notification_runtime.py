from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import outcome_service

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("source", ["network_receipt", "tonconnect_response"])
async def test_successful_payout_sends_one_localized_notice_with_stable_links(monkeypatch, source):
    from app.bot import bot as bot_module, keyboards

    bot = SimpleNamespace(send_animation=AsyncMock())
    monkeypatch.setattr(bot_module, "get_bot", lambda: bot)
    monkeypatch.setattr(keyboards, "_webapp_url", lambda path: "https://example.com/app/")
    mark = AsyncMock()
    monkeypatch.setattr(outcome_service, "mark_withdraw_outcome_delivery", mark)
    monkeypatch.setattr(outcome_service, "get_settings", lambda: SimpleNamespace(TON_NETWORK="mainnet"))
    bundle = SimpleNamespace(tg_id=123, global_id=456, request_id=42, outcome_kind="success", locale="ru",
        metadata={"status":"PAID", "amount":"11", "confirmation_source":source,
                  "tx_hash":"11" * 32 if source == "network_receipt" else "",
                  "external_message_hash":"22" * 32 if source == "tonconnect_response" else ""})
    assert await outcome_service.send_withdraw_outcome_telegram_notification(AsyncMock(), bundle=bundle)
    bot.send_animation.assert_awaited_once()
    kwargs=bot.send_animation.await_args.kwargs
    assert kwargs["chat_id"] == 123
    assert "Выплата №42" in kwargs["caption"] and "11.00000000 EFHC" in kwargs["caption"]
    assert "http" not in kwargs["caption"] and "Web-Profile" not in kwargs["caption"]
    assert str(kwargs["animation"].path).endswith("efhc-daily-earth.mp4")
    buttons=kwargs["reply_markup"].inline_keyboard
    assert buttons[0][0].text == "Открыть приложение"
    assert buttons[0][0].web_app.url == "https://example.com/app/"
    assert buttons[1][0].text == "Транзакция в TON"
    from base64 import urlsafe_b64encode
    expected = urlsafe_b64encode(bytes.fromhex("11" * 32 if source == "network_receipt" else "22" * 32)).decode().rstrip("=")
    assert buttons[1][0].url == "https://tonviewer.com/transaction/" + expected
    assert mark.await_args.kwargs["status"] == "sent"


@pytest.mark.parametrize("kind,status", [("rejected","REJECTED"),("success","PENDING"),("success","CANCELED"),("success","ERROR")])
async def test_non_successful_payout_never_sends_bot_message(monkeypatch, kind, status):
    from app.bot import bot as bot_module

    bot = SimpleNamespace(send_animation=AsyncMock())
    monkeypatch.setattr(bot_module, "get_bot", lambda: bot)
    mark = AsyncMock()
    monkeypatch.setattr(outcome_service, "mark_withdraw_outcome_delivery", mark)
    bundle = SimpleNamespace(tg_id=123, global_id=456, request_id=42,
        outcome_kind=kind, locale="ru", metadata={"status":status})
    assert not await outcome_service.send_withdraw_outcome_telegram_notification(AsyncMock(), bundle=bundle)
    bot.send_animation.assert_not_awaited()
    assert mark.await_args.kwargs["status"] == "not_applicable"
