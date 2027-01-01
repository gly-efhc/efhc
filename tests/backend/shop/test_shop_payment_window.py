from datetime import UTC, datetime, timedelta

import pytest

from app.domain.finance.shop_payment_window import (
    CONFIRMATION_SECONDS, PAYMENT_SECONDS, confirmation_deadline,
    shop_payment_window_error,
)


@pytest.mark.parametrize(("paid", "seen", "error"), [
    (0, 1, None),
    (600, 600, None),
    (840, 1200, None),
    (899, 2640, None),
    (900, 1200, "INTENT_EXPIRED"),
    (840, 2700, None),
    (840, 86400, None),
    (-1, 1200, "INTENT_EXPIRED"),
])
def test_shop_payment_deadline_is_independent_of_confirmation(
    paid, seen, error,
):
    issue = datetime(2026, 1, 1, tzinfo=UTC)
    deadline = issue + timedelta(seconds=PAYMENT_SECONDS)
    assert confirmation_deadline(issue) == issue + timedelta(seconds=CONFIRMATION_SECONDS)
    seen_at = issue + timedelta(seconds=seen)
    assert shop_payment_window_error(
        issued_at=issue, payment_deadline=deadline,
        paid_at=issue + timedelta(seconds=paid),
        first_seen_at=seen_at, checked_at=seen_at,
    ) == error

def test_shop_deadline_cannot_extend_past_fifteen_minutes():
    issue = datetime(2026, 1, 1, tzinfo=UTC)
    assert shop_payment_window_error(
        issued_at=issue,
        payment_deadline=issue + timedelta(minutes=45),
        paid_at=issue + timedelta(minutes=16),
        first_seen_at=issue + timedelta(minutes=17),
        checked_at=issue + timedelta(minutes=18),
    ) == "INTENT_EXPIRED"


def test_payment_intent_flow_truth_datetime_annotation_resolves():
    from typing import get_type_hints

    from app.services.payment_intents_service import _build_intent_flow_truth

    assert get_type_hints(_build_intent_flow_truth)["confirmation_expires_at"] == datetime | None
