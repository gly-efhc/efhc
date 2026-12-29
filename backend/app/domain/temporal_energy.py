(
    'Pure reference model for cycle 0070; not a runtime settlement '
    'entry point.\n\nInputs are verified, coverage-bounded ownership '
    'and binding intervals.\nUnknown ownership must not be represented '
    'as a proven VIP interval.\nCaller supplies canonical rates and a '
    'qualified prospective panel boundary.\n'
)

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

_MICROS_PER_SECOND = 1_000_000
_D8_SCALE = 100_000_000


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")


def _micros(delta: timedelta) -> int:
    return (
        delta.days * 86400 + delta.seconds
    ) * _MICROS_PER_SECOND + delta.microseconds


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
    (
        'Canonical normalized wallet address and a proven finite '
        'interval.'
    )

    wallet: str
    interval: Interval
    nft_address: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class CountedVipPeriod:
    interval: Interval
    nft_count: int | None


VIP_PANELS_PER_NFT = 100
MAX_VIP_LEVEL = 10
VIP_CAPACITY_CUTOVER_KEY = "energy.vip_capacity_cutover_at"


def vip_panel_capacity(nft_count: int) -> int:
    if type(nft_count) is not int or nft_count < 0:
        raise ValueError("nonnegative integer NFT count required")
    return VIP_PANELS_PER_NFT * min(MAX_VIP_LEVEL, nft_count)


def merge_intervals(
    intervals: Iterable[Interval],
) -> tuple[Interval, ...]:
    """Union overlapping and adjacent half-open intervals."""
    result: list[Interval] = []
    for current in sorted(intervals, key=lambda x: (x.start, x.end)):
        if result and current.start <= result[-1].end:
            last = result.pop()
            result.append(
                Interval(last.start, max(last.end, current.end))
            )
        else:
            result.append(current)
    return tuple(result)


def verified_vip_intervals(
    ownership: Iterable[WalletPeriod],
    bindings_for_owner: Iterable[WalletPeriod],
) -> tuple[Interval, ...]:
    (
        'Account VIP-status history: OR over all eligible direct-owner '
        'wallets.\n\n    The intersection boundaries are actual '
        'verified binding/ownership\n    event times or the limits of '
        'qualified coverage. The union ensures\n    first eligible '
        'wallet opens the interval and loss of the last closes\n    '
        'it; overlap or an adjacent handoff never doubles the VIP '
        'increment.\n    '
    )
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


def verified_counted_vip_intervals(
    ownership: Iterable[WalletPeriod],
    bindings_for_owner: Iterable[WalletPeriod],
    cutover_at: datetime | None,
) -> tuple[CountedVipPeriod, ...]:
    (
        'Unique NFT evidence per half-open time segment, never wallet '
        'count.\n\n    Before the prospective cutover retain the exact '
        'historical OR semantics.\n    Missing item identities prove '
        'at most one NFT; they do not add to known\n    unique item '
        'counts. The collection replay always supplies item '
        'addresses.\n    '
    )
    ownership = tuple(ownership)
    bindings_for_owner = tuple(bindings_for_owner)
    union = verified_vip_intervals(ownership, bindings_for_owner)
    if cutover_at is None:
        return tuple(CountedVipPeriod(period, None) for period in union)
    _require_aware(cutover_at)
    result = []
    for period in union:
        if period.start < cutover_at:
            result.append(
                CountedVipPeriod(
                    Interval(period.start, min(period.end, cutover_at)),
                    None,
                )
            )

    by_wallet: dict[str, list[Interval]] = defaultdict(list)
    for binding in bindings_for_owner:
        by_wallet[binding.wallet].append(binding.interval)
    per_item: dict[str | None, list[Interval]] = defaultdict(list)
    for owned in ownership:
        for bound in by_wallet.get(owned.wallet, ()):
            left = max(cutover_at, owned.interval.start, bound.start)
            right = min(owned.interval.end, bound.end)
            if left < right:
                per_item[owned.nft_address].append(
                    Interval(left, right)
                )
    events: dict[datetime, list[tuple[str | None, int]]] = defaultdict(
        list
    )
    for item, intervals in per_item.items():
        for period in merge_intervals(intervals):
            events[period.start].append((item, 1))
            events[period.end].append((item, -1))
    active: set[str | None] = set()
    previous: datetime | None = None
    for point, changes in sorted(events.items()):
        count = max(len(active - {None}), int(None in active))
        if previous is not None and previous < point and count:
            if (
                result
                and result[-1].nft_count == count
                and result[-1].interval.end == previous
            ):
                prior = result.pop()
                result.append(
                    CountedVipPeriod(
                        Interval(prior.interval.start, point), count
                    )
                )
            else:
                result.append(
                    CountedVipPeriod(Interval(previous, point), count)
                )
        for item, delta in changes:
            if delta < 0:
                active.remove(item)
            else:
                active.add(item)
        previous = point
    return tuple(result)


def _rate_units(rate: Decimal) -> int:
    if (
        not isinstance(rate, Decimal)
        or not rate.is_finite()
        or rate < 0
    ):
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
    (
        'Prospective panel delta; do not pass an unqualified '
        'historical baseline.\n\n    Remainder is the fractional D8 '
        'numerator modulo one million. Carry it\n    across '
        'checkpoints instead of rounding each segment. The caller '
        'persists\n    it only at authorized financial boundaries; '
        'read projections do not write.\n    '
    )
    for value in (start, expires_at, as_of):
        _require_aware(value)
    if (
        not isinstance(remainder, int)
        or not 0 <= remainder < _MICROS_PER_SECOND
    ):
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
