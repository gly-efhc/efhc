"""Shop payment deadline and separate checkout/reservation window."""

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
        or paid_at >= issued_at + timedelta(seconds=PAYMENT_SECONDS)
    ):
        return "INTENT_EXPIRED"
    # The caller validates first_seen_at and checked_at using the
    # canonical 10-day P0 barrier before settlement. Its existing
    # signature is retained; neither timestamp is a 45-minute cutoff.
    return None
