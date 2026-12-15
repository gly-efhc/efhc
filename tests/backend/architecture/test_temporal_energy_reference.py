from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.finance.temporal_energy import (
    Generation, Interval, VerifiedBinding, VerifiedOwnership,
    panel_generation, vip_periods_for_owner,
)

T = datetime(2026, 1, 1, tzinfo=timezone.utc)
BASE = Decimal("0.00000692")
VIP = Decimal("0.00000741")


def day(n):
    return T + timedelta(days=n)


def period(a, b):
    return Interval(day(a), day(b))


def generation(periods=(), *, now=day(180), **kwargs):
    return panel_generation(panel_start=T, panel_end=day(180), as_of=now,
                            vip_periods=periods, base_rate=BASE, vip_rate=VIP,
                            **kwargs)


@pytest.mark.parametrize(("periods", "expected"), [
    ((), "107.61984000"),
    ((period(0, 180),), "115.24032000"),
    ((period(30, 90),), "110.16000000"),
    ((period(30, 60), period(45, 90)), "110.16000000"),
    ((period(-30, 0), period(180, 200)), "107.61984000"),
])
def test_exact_generation(periods, expected):
    assert generation(periods).kwh == Decimal(expected)


def test_binding_and_ownership_intersection_with_own_wallet_transfer():
    bindings = [VerifiedBinding(1, "a", period(20, 80)),
                VerifiedBinding(1, "b", period(40, 100)),
                VerifiedBinding(2, "c", period(0, 180))]
    ownership = [VerifiedOwnership("a", period(0, 60)),
                 VerifiedOwnership("b", period(60, 90)),
                 VerifiedOwnership("b", period(70, 95)),
                 VerifiedOwnership("c", period(0, 180))]
    assert vip_periods_for_owner(1, bindings, ownership) == (period(20, 95),)


def test_unregistered_owner_and_unknown_tail_never_award_unproven_premium():
    ownership = [VerifiedOwnership("a", period(10, 20))]
    assert vip_periods_for_owner(1, [], ownership) == ()
    proven = vip_periods_for_owner(1, [VerifiedBinding(1, "a", period(0, 180))],
                                   ownership)
    assert proven == (period(10, 20),)
    assert generation(proven).kwh == Decimal("108.04320000")


def test_expiry_and_before_activation():
    assert generation(now=day(365)) == generation()
    assert generation(now=day(-1)) == Generation(0, 0)


def test_preserve_sub_d8_checkpoint_remainder():
    result = Generation(0, 0)
    for i in range(1000):
        start = T + timedelta(milliseconds=i)
        end = start + timedelta(milliseconds=1)
        result = generation(now=end, checkpoint_at=start,
                            checkpoint_units_d8=result.units_d8,
                            checkpoint_remainder=result.remainder)
    assert result == generation(now=T + timedelta(seconds=1))
    assert result == Generation(692, 0)


def test_checkpoint_rejects_reversed_time():
    with pytest.raises(ValueError):
        generation(now=day(1), checkpoint_at=day(2))


def test_naive_timestamp_rejected():
    with pytest.raises(ValueError):
        Interval(datetime(2026, 1, 1), day(1))
