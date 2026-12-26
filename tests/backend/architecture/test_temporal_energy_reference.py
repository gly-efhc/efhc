from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.temporal_energy import (
    CountedVipPeriod,
    Interval,
    WalletPeriod,
    merge_intervals,
    project_panel_delta,
    verified_counted_vip_intervals,
    verified_vip_intervals,
    vip_panel_capacity,
)

T = datetime(2026, 1, 1, tzinfo=timezone.utc)
BASE = Decimal("0.00000692")
VIP = Decimal("0.00000741")


def day(n):
    return T + timedelta(days=n)


def span(a, b):
    return Interval(day(a), day(b))


def project(start, expiry, as_of, periods=(), remainder=0):
    return project_panel_delta(
        start=start, expires_at=expiry, as_of=as_of,
        proven_vip=periods, base_rate=BASE, vip_rate=VIP,
        remainder=remainder,
    )


def test_union_and_exact_eligibility_with_own_wallet_transfer():
    ownership = [
        WalletPeriod("a", span(0, 30)),
        WalletPeriod("b", span(30, 90)),
        WalletPeriod("a", span(15, 55)),
        WalletPeriod("unregistered", span(0, 180)),
    ]
    bindings = [
        WalletPeriod("a", span(10, 40)),
        WalletPeriod("b", span(20, 60)),
    ]
    assert verified_vip_intervals(ownership, bindings) == (span(10, 60),)
    assert merge_intervals([span(2, 5), span(0, 2), span(4, 7)]) == (span(0, 7),)


def test_unregistered_owner_not_eligible_until_verified_binding():
    ownership = [WalletPeriod("a", span(0, 180))]
    assert verified_vip_intervals(ownership, []) == ()
    assert verified_vip_intervals(
        ownership, [WalletPeriod("a", span(40, 70))]
    ) == (span(40, 70),)


def test_generation_lifetime_and_multiple_nft_overlap():
    assert project(T, day(180), day(365)).kwh == Decimal("107.61984000")
    assert project(T, day(180), day(365), [span(0, 200)]).kwh == Decimal("115.24032000")
    assert project(T, day(180), day(365), [span(30, 70), span(60, 90)]).kwh == Decimal("110.16000000")


def test_bounds_and_unknown_bonus():
    assert project(T, day(180), day(0)).kwh == 0
    assert project(T, day(180), day(365), [span(181, 365)]).kwh == Decimal("107.61984000")
    # Only the verified prefix is passed in, no extrapolation beyond coverage.
    result = project(T, day(180), day(2), [span(0, 1)])
    assert result.kwh == Decimal("1.23811200")


def test_checkpoint_partition_preserves_fraction():
    start = T
    total = 0
    remainder = 0
    for i in range(1000):
        end = T + timedelta(milliseconds=i + 1)
        delta = project(start, day(180), end, remainder=remainder)
        total += delta.d8_units
        remainder = delta.remainder
        start = end
    whole = project(T, day(180), T + timedelta(seconds=1))
    assert (total, remainder) == (whole.d8_units, whole.remainder) == (692, 0)


def test_half_second_vip_remainder_is_exact():
    half = T + timedelta(microseconds=500000)
    second = T + timedelta(seconds=1)
    delta = project(T, day(180), second, [Interval(T, half)])
    assert (delta.d8_units, delta.remainder) == (716, 500000)


def test_invalid_input_rejected():
    with pytest.raises(ValueError):
        Interval(T, T)
    with pytest.raises(ValueError):
        Interval(T.replace(tzinfo=None), day(1))
    with pytest.raises(ValueError):
        project(T, day(180), day(1), remainder=1000000)


def test_counted_ownership_keeps_old_or_and_deduplicates_nft_handoffs():
    ownership = [
        WalletPeriod("a", span(0, 4), "nft-1"),
        WalletPeriod("b", span(4, 8), "nft-1"),
        WalletPeriod("a", span(2, 6), "nft-2"),
        WalletPeriod("a", span(2, 5), "nft-2"),  # duplicate proof
        WalletPeriod("unbound", span(0, 9), "nft-3"),
    ]
    bindings = [WalletPeriod("a", span(0, 9)), WalletPeriod("b", span(0, 9))]
    assert verified_counted_vip_intervals(ownership, bindings, day(1)) == (
        CountedVipPeriod(span(0, 1), None),
        CountedVipPeriod(span(1, 2), 1),
        CountedVipPeriod(span(2, 6), 2),
        CountedVipPeriod(span(6, 8), 1),
    )
    assert [vip_panel_capacity(count) for count in (0, 1, 2, 10, 11)] == [
        0, 100, 200, 1000, 1000,
    ]
