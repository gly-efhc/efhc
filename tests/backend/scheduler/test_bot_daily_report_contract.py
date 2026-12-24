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
    assert "123.12345678 kWh" in text and "13:04:05" in text and "—" in text
