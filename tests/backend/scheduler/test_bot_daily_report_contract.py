"""daily report qualified display and callback shape, no Telegram network."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.bot.daily_report import (
    DailyReportFacts, DailyReportView, QualifiedMetric, render_daily_caption,
)


def test_cumulative_observation_uses_real_time_without_forging_interval_boundary():
    end = datetime(2026, 12, 24, 13, tzinfo=UTC)
    facts = DailyReportFacts(
        end - timedelta(days=1), end,
        QualifiedMetric(None),
        QualifiedMetric(Decimal("123.12345678"), end + timedelta(minutes=4, seconds=5)),
        QualifiedMetric(2, end), QualifiedMetric(3, end),
        QualifiedMetric(5, end), QualifiedMetric(1, end, end-timedelta(days=1)),
    )
    text = render_daily_caption(facts, language="ru", view=DailyReportView.ENERGY)
    assert "123.12345678 kWh" in text and "—" in text
    assert "13:04:05" not in text and "2026-12-24" not in text and "UTC" not in text



def test_invite_prefers_synced_application_locale(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.bot import referral_invites as invites

    @asynccontextmanager
    async def transaction():
        yield object()

    monkeypatch.setattr(invites, "get_session_factory", lambda: SimpleNamespace(begin=transaction))
    monkeypatch.setattr(invites, "get_user_by_telegram_subject", AsyncMock(return_value=SimpleNamespace(
        is_active=True, global_id=123,
    )))
    synced = AsyncMock(return_value="pt-BR")
    monkeypatch.setattr(invites, "read_synced_notification_language", synced)
    monkeypatch.setattr(invites, "get_or_create_referral_code", AsyncMock(return_value="SYNTHETIC"))
    monkeypatch.setattr(invites, "build_referral_link", lambda code: "https://example.test/" + code)
    link, language = asyncio.run(invites.owner_invite_details(42, "ru"))
    assert link == "https://example.test/SYNTHETIC"
    assert language == "pt-BR"
    synced.return_value = None
    _, fallback = asyncio.run(invites.owner_invite_details(42, "uk"))
    assert fallback == "uk"
