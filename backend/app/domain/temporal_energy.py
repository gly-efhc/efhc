"""Pure reference model for cycle 0070; not a runtime settlement entry point.

Inputs are verified, coverage-bounded ownership and binding intervals.
Unknown ownership must not be represented as a proven VIP interval.
Caller supplies canonical rates and a qualified prospective panel boundary.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Iterable

_MICROS_PER_SECOND = 1_000_000
_D8_SCALE = 100_000_000


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")


def _micros(delta: timedelta) -> int:
    return ((delta.days * 86400 + delta.seconds) * _MICROS_PER_SECOND
            + delta.microseconds)


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        _require_aware(self.start)
        _require_aware(self.end)
        if self.end <= self.start:
            raise ValueError("non-empty half-open interval required")


@dataclass(frozen=True)
class WalletPeriod:
    """Canonical normalized wallet address and a proven finite interval."""

    wallet: str
    interval: Interval


def merge_intervals(intervals: Iterable[Interval]) -> tuple[Interval, ...]:
    """Union overlapping and adjacent half-open intervals."""
    result: list[Interval] = []
    for current in sorted(intervals, key=lambda x: (x.start, x.end)):
        if result and current.start <= result[-1].end:
            last = result.pop()
            result.append(Interval(last.start, max(last.end, current.end)))
        else:
            result.append(current)
    return tuple(result)


def verified_vip_intervals(
    ownership: Iterable[WalletPeriod],
    bindings_for_owner: Iterable[WalletPeriod],
) -> tuple[Interval, ...]:
    """Account VIP-status history: OR over all eligible direct-owner wallets.

    The intersection boundaries are actual verified binding/ownership
    event times or the limits of qualified coverage. The union ensures
    first eligible wallet opens the interval and loss of the last closes
    it; overlap or an adjacent handoff never doubles the VIP increment.
    """
    by_wallet: dict[str, list[Interval]] = defaultdict(list)
    for entry in bindings_for_owner:
        by_wallet[entry.wallet].append(entry.interval)
    intersections: list[Interval] = []
    for owned in ownership:
        for bound in by_wallet.get(owned.wallet, ()):
            start = max(owned.interval.start, bound.start)
            end = min(owned.interval.end, bound.end)
            if start < end:
                intersections.append(Interval(start, end))
    return merge_intervals(intersections)


def _rate_units(rate: Decimal) -> int:
    if not isinstance(rate, Decimal) or not rate.is_finite() or rate < 0:
        raise ValueError("finite nonnegative Decimal rate required")
    scaled = rate * _D8_SCALE
    if scaled != scaled.to_integral_value():
        raise ValueError("rate must have exact D8 precision")
    return int(scaled)


@dataclass(frozen=True)
class EnergyDelta:
    d8_units: int
    remainder: int

    @property
    def kwh(self) -> Decimal:
        return Decimal(self.d8_units).scaleb(-8)


def project_panel_delta(
    *,
    start: datetime,
    expires_at: datetime,
    as_of: datetime,
    proven_vip: Iterable[Interval],
    base_rate: Decimal,
    vip_rate: Decimal,
    remainder: int = 0,
) -> EnergyDelta:
    """Prospective panel delta; do not pass an unqualified historical baseline.

    Remainder is the fractional D8 numerator modulo one million. Carry it
    across checkpoints instead of rounding each segment. The caller persists
    it only at authorized financial boundaries; read projections do not write.
    """
    for value in (start, expires_at, as_of):
        _require_aware(value)
    if not isinstance(remainder, int) or not 0 <= remainder < _MICROS_PER_SECOND:
        raise ValueError("invalid fractional remainder")
    base = _rate_units(base_rate)
    vip = _rate_units(vip_rate)
    if vip < base:
        raise ValueError("VIP rate below BASE")
    end = min(expires_at, as_of)
    if end <= start:
        return EnergyDelta(0, remainder)
    elapsed = _micros(end - start)
    vip_us = 0
    for period in merge_intervals(proven_vip):
        left, right = max(start, period.start), min(end, period.end)
        if left < right:
            vip_us += _micros(right - left)
    numerator = remainder + base * elapsed + (vip - base) * vip_us
    units, residual = divmod(numerator, _MICROS_PER_SECOND)
    return EnergyDelta(units, residual)
