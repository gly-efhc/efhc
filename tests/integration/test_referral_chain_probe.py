"""One bounded, offline Telegram referral flow using the real application."""
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.types import Message
from app.bot import bot as runtime, keyboards
from app.routes import system_routes
from app.services import referral_service
from sqlalchemy import text

from test_referral_api import _client_for_user, _global_id_for_tg, _insert_user_identity
from test_telegram_webhook_transaction_postgresql import FakeRequest

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_real_dispatcher_referral_start_to_inactive_roster(
    db_session, integration_session_factory, next_referral_tg_id, monkeypatch
):
    inviter_tg, newbie_tg = next_referral_tg_id(), next_referral_tg_id()
    inviter = await _insert_user_identity(
        db_session, tg_id=inviter_tg, username="synthetic_inviter"
    )
    await db_session.commit()
    monkeypatch.setattr(referral_service, "BOT_USERNAME", "EFHC_GEME_bot")
    monkeypatch.setattr(keyboards, "settings", SimpleNamespace(WEBAPP_URL="https://example.test/efhc"))
    monkeypatch.setattr(system_routes, "get_settings", lambda: SimpleNamespace(
        TELEGRAM_WEBHOOK_SECRET="synthetic-referral-probe", env_normalized="ci"
    ))
    bot = Bot(token="123456:synthetic-token")
    monkeypatch.setattr(runtime, "_bot", bot)
    # Stub the outbound network boundary ONLY. No remote bot calls.
    send_photo = AsyncMock()
    monkeypatch.setattr(Message, "answer_photo", send_photo)
    async def forbidden_remote(*args, **kwargs):
        raise AssertionError("Unexpected outbound Telegram request")
    monkeypatch.setattr(Bot, "__call__", forbidden_remote)
    try:
        async with integration_session_factory() as db:
            async with _client_for_user(db=db, tg_id=inviter_tg) as client:
                response = await client.get("/api/referrals/stats/me")
                assert response.status_code == 200, response.text
                stats = response.json()
                assert stats["total_referrals"] == 0
                code = stats["referral_code"]
                url = urlsplit(stats["referral_link"])
                assert url.netloc == "t.me"
                assert url.path == "/EFHC_GEME_bot"
                start = parse_qs(url.query)["start"][0]
                assert start == f"ref_{code}"
        async with integration_session_factory() as db:
            persisted = await db.scalar(text(
                "SELECT code FROM efhc_core.referral_codes WHERE inviter_global_id=:gid"
            ), {"gid": inviter})
            assert persisted == code
        payload = {
            "update_id": 912345001,
            "message": {
                "message_id": 1, "date": 1798047000,
                "chat": {"id": newbie_tg, "type": "private"},
                "from": {"id": newbie_tg, "is_bot": False, "first_name": "Synthetic", "username": "synthetic_invitee"},
                "text": f"/start {start}",
                "entities": [{"type": "bot_command", "offset": 0, "length": 6}],
            },
        }
        for expected in ({"status": "ok"}, {"status": "ok", "dedupe": True}):
            async with integration_session_factory() as db:
                actual = await system_routes.telegram_webhook(
                    FakeRequest(payload), x_telegram_bot_api_secret_token="synthetic-referral-probe",
                    db=db, x_event_id=None, x_delivery_id=None, x_update_id=None,
                )
                assert actual == expected
        send_photo.assert_awaited_once()
        async with integration_session_factory() as db:
            newbie = await _global_id_for_tg(db, newbie_tg)
            row = (await db.execute(text(
                "SELECT inviter_global_id, activated_at FROM efhc_core.referral_links WHERE invitee_global_id=:gid"
            ), {"gid": newbie})).one()
            assert row.inviter_global_id == inviter and row.activated_at is None
            async with _client_for_user(db=db, tg_id=inviter_tg) as client:
                response = await client.get("/api/referrals/stats/me")
                assert response.status_code == 200, response.text
                stats = response.json()
                assert (stats["total_referrals"], stats["inactive_referrals"], stats["active_referrals"]) == (1, 1, 0)
                roster = await client.get("/api/referrals/inactive/me")
                assert roster.status_code == 200, roster.text
                assert [x["global_id"] for x in roster.json()["items"]] == [f"{newbie:010d}"]
        print("EFHC_REFERRAL_CHAIN_PASS: persisted link -> webhook -> aiogram -> new account -> one inactive referral -> replay deduplicated")
    finally:
        await bot.session.close()
