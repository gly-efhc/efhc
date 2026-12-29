"""Timing of an issued external Shop payment (OWNER R137)."""

from datetime import datetime, timedelta

PAYMENT_SECONDS = 900
CONFIRMATION_SECONDS = 2700
CONFIRMATION_INTERVAL_SQL = f"INTERVAL '{CONFIRMATION_SECONDS} seconds'"


def confirmation_deadline(issued_at: datetime) -> datetime:
    return issued_at + timedelta(seconds=CONFIRMATION_SECONDS)


def shop_payment_window_error(
    *,
    issued_at: datetime,
    payment_deadline: datetime,
    paid_at: datetime,
    first_seen_at: datetime,
    checked_at: datetime,
) -> str | None:
    # TON provides whole seconds; a payment in the same second is valid.
    if (
        paid_at < issued_at.replace(microsecond=0)
        or paid_at >= payment_deadline
    ):
        return "INTENT_EXPIRED"
    deadline = confirmation_deadline(issued_at)
    if first_seen_at >= deadline or checked_at >= deadline:
        return "SHOP_CONFIRMATION_WINDOW_EXPIRED"
    return None
