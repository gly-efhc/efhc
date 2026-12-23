from datetime import UTC, datetime, timedelta

import pytest

from app.domain.finance.shop_payment_window import (
    CONFIRMATION_SECONDS, PAYMENT_SECONDS, confirmation_deadline,
    shop_payment_window_error,
)


@pytest.mark.parametrize(("paid", "seen", "error"), [
    (600, 600, None),
    (840, 1200, None),
    (840, 2640, None),
    (900, 1200, "INTENT_EXPIRED"),
    (840, 2700, "SHOP_CONFIRMATION_WINDOW_EXPIRED"),
])
def test_shop_payment_and_confirmation_windows(paid, seen, error):
    issue = datetime(2026, 1, 1, tzinfo=UTC)
    deadline = issue + timedelta(seconds=PAYMENT_SECONDS)
    assert confirmation_deadline(issue) == issue + timedelta(seconds=CONFIRMATION_SECONDS)
    seen_at = issue + timedelta(seconds=seen)
    assert shop_payment_window_error(
        issued_at=issue, payment_deadline=deadline, paid_at=issue + timedelta(seconds=paid),
        first_seen_at=seen_at, checked_at=seen_at,
    ) == error


def test_payment_intent_flow_truth_datetime_annotation_resolves():
    from typing import get_type_hints

    from app.services.payment_intents_service import _build_intent_flow_truth

    assert get_type_hints(_build_intent_flow_truth)["confirmation_expires_at"] == datetime | None
