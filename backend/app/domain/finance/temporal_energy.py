"""Pure prospective temporal-energy reference (cycle 0070, Q1151–Q1153).

Inputs must be verified by the persistence/provider layer. Finite, proven
ownership intervals are required; an unknown tail is never extrapolated.
This module performs no I/O, wallet checks, balance or checkpoint writes.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable

_MICROS_PER_SECOND = 1_000_000
_D8 = Decimal("0.00000001")


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware datetime is required")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class Interval:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        object.__setattr__(self, "start", _utc(self.start))
        object.__setattr__(self, "end", _utc(self.end))
        if self.end < self.start:
            raise ValueError("Reversed interval")

    @property
    def micros(self) -> int:
        delta = self.end - self.start
        return ((delta.days * 86400 + delta.seconds) * _MICROS_PER_SECOND
                + delta.microseconds)

    def intersect(self, other: Interval) -> Interval | None:
        start, end = max(self.start, other.start), min(self.end, other.end)
        return Interval(start, end) if start < end else None


@dataclass(frozen=True)
class VerifiedOwnership:
    wallet_address: str
    interval: Interval


@dataclass(frozen=True)
class VerifiedBinding:
    global_id: int
    wallet_address: str
    interval: Interval


def union_intervals(intervals: Iterable[Interval]) -> tuple[Interval, ...]:
    """Union overlapping or adjacent half-open intervals, never double-count."""
    merged: list[Interval] = []
    for item in sorted(intervals, key=lambda x: (x.start, x.end)):
        if not item.micros:
            continue
        if merged and item.start <= merged[-1].end:
            previous = merged[-1]
            merged[-1] = Interval(previous.start, max(previous.end, item.end))
        else:
            merged.append(item)
    return tuple(merged)


def vip_periods_for_owner(
    global_id: int,
    bindings: Iterable[VerifiedBinding],
    ownerships: Iterable[VerifiedOwnership],
) -> tuple[Interval, ...]:
    """Q1151: only verified ownership intersecting verified binding counts.

    The caller supplies canonically normalized addresses and only proven
    finite intervals. Multiple NFT or wallets never multiply the rate.
    """
    by_wallet: dict[str, list[Interval]] = defaultdict(list)
    for binding in bindings:
        if binding.global_id == global_id:
            by_wallet[binding.wallet_address].append(binding.interval)
    eligible = {wallet: union_intervals(periods)
                for wallet, periods in by_wallet.items()}
    result: list[Interval] = []
    for ownership in ownerships:
        for binding in eligible.get(ownership.wallet_address, ()):
            overlap = binding.intersect(ownership.interval)
            if overlap is not None:
                result.append(overlap)
    return union_intervals(result)


def _rate_units(rate: Decimal) -> int:
    if not rate.is_finite() or rate < 0:
        raise ValueError("Invalid rate")
    numerator, denominator = rate.as_integer_ratio()
    units, remainder = divmod(numerator * 100_000_000, denominator)
    if remainder:
        raise ValueError("Rate must be an exact D8 value")
    return units


@dataclass(frozen=True)
class Generation:
    units_d8: int
    remainder: int

    @property
    def kwh(self) -> Decimal:
        return Decimal(self.units_d8).scaleb(-8)


def panel_generation(
    *,
    panel_start: datetime,
    panel_end: datetime,
    as_of: datetime,
    vip_periods: Iterable[Interval],
    base_rate: Decimal,
    vip_rate: Decimal,
    checkpoint_at: datetime | None = None,
    checkpoint_units_d8: int = 0,
    checkpoint_remainder: int = 0,
) -> Generation:
    """Q1152/Q1153: BASE plus proven VIP, exact per-panel D8 with remainder.

    For prospective checkpoints, pass the already protected amount and exact
    carried numerator remainder. A checkpoint is not authorization to rewrite
    historical amounts. Unknown premium remains outside this result.
    """
    panel = Interval(panel_start, panel_end)
    now = _utc(as_of)
    base, vip = _rate_units(base_rate), _rate_units(vip_rate)
    if vip < base:
        raise ValueError("VIP rate below BASE")
    if checkpoint_units_d8 < 0 or not 0 <= checkpoint_remainder < _MICROS_PER_SECOND:
        raise ValueError("Invalid checkpoint")
    if checkpoint_at is None:
        if checkpoint_units_d8 or checkpoint_remainder:
            raise ValueError("Checkpoint amount requires a timestamp")
        start = panel.start
    else:
        start = _utc(checkpoint_at)
        if not panel.start <= start <= panel.end or now < start:
            raise ValueError("Checkpoint outside supported time window")
    end = min(panel.end, now)
    if end <= start:
        return Generation(checkpoint_units_d8, checkpoint_remainder)
    window = Interval(start, end)
    proven = union_intervals(vip_periods)
    vip_micros = sum(overlap.micros for item in proven
                     if (overlap := item.intersect(window)) is not None)
    numerator = (base * window.micros + (vip - base) * vip_micros
                 + checkpoint_remainder)
    units, remainder = divmod(numerator, _MICROS_PER_SECOND)
    return Generation(checkpoint_units_d8 + units, remainder)
