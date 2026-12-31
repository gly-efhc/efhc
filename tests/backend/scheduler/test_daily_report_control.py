"""Targeted contract for system rollout and complete HUB seed."""
from datetime import UTC, datetime, timedelta

from app.core.daily_report_control import (
    enabled_for_period,
    next_period_end,
    parse_control,
)
from app.release.initial_data import SYSTEM_MANAGED_HUB_LINKS
from app.services.hub_reserved_links import RESERVED_HUB_LINKS


def test_daily_report_enable_starts_at_next_utc_boundary():
    now = datetime(2026, 12, 31, 18, 30, tzinfo=UTC)
    boundary = datetime(2027, 1, 1, 13, tzinfo=UTC)
    assert next_period_end(now) == boundary
    assert next_period_end(boundary) == boundary + timedelta(days=1)
    policy = parse_control(boundary.isoformat())
    assert not enabled_for_period(policy, boundary - timedelta(days=1))
    assert enabled_for_period(policy, boundary)
    assert not enabled_for_period(parse_control("off"), boundary)
    assert not enabled_for_period(parse_control("invalid"), boundary)


def test_required_hub_seed_has_all_four_reserved_links():
    assert set(SYSTEM_MANAGED_HUB_LINKS) == set(RESERVED_HUB_LINKS)
    assert SYSTEM_MANAGED_HUB_LINKS["efhc_ceo"]["is_active"] is False
    assert SYSTEM_MANAGED_HUB_LINKS["efhc_admin"]["is_active"] is True
    for code, (_, order) in RESERVED_HUB_LINKS.items():
        assert SYSTEM_MANAGED_HUB_LINKS[code]["sort_order"] == order
