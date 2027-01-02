"""Absolute UTC phase arithmetic for Q1071 (no scheduler lifecycle)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from time import monotonic
from typing import Literal

from app.lib.ton_address import canonicalize_ton_address

Provider = Literal["tonapi", "toncenter"]
PERIOD_SEC = 1800
REQUEST_ADMISSION_SEC = 780
PASS_WARNING_SEC = 840
PHASE_RESERVE_SEC = 120
PHASE_SEC: dict[Provider, int] = {"tonapi": 0, "toncenter": 900}


class RequestAdmissionClosed(RuntimeError):
    """Normal budget exhaustion, not a provider/network error."""


@dataclass(frozen=True, slots=True)
class ProviderPassBudget:
    started_at: float
    clock: Callable[[], float] = monotonic

    @classmethod
    def start(
        cls, clock: Callable[[], float] = monotonic
    ) -> ProviderPassBudget:
        return cls(clock(), clock)

    @property
    def elapsed(self) -> float:
        return max(0.0, self.clock() - self.started_at)

    @property
    def admission_open(self) -> bool:
        return self.elapsed < REQUEST_ADMISSION_SEC

    def require_admission(self) -> None:
        if not self.admission_open:
            raise RequestAdmissionClosed(
                "provider request admission closed"
            )


@dataclass(frozen=True, slots=True)
class VerificationSliceBudget(ProviderPassBudget):
    """Stop starting HTTP before the 60-second worker deadline."""

    @property
    def admission_open(self) -> bool:
        return self.elapsed < 38.0


def latest_due_slot(
    provider: Provider, now_epoch_sec: int
) -> int | None:
    (
        'Latest scheduled UTC epoch second; never derive from '
        'completion time.\n\n    Caller owns persistent claim/progress '
        'and coalesces missed slots.\n    This function does not claim '
        'a slot or assert that it completed.\n    '
    )
    phase = PHASE_SEC[provider]
    if type(now_epoch_sec) is not int or now_epoch_sec < 0:
        raise ValueError(
            "UTC epoch seconds must be a nonnegative integer"
        )
    if now_epoch_sec < phase:
        return None
    return phase + ((now_epoch_sec - phase) // PERIOD_SEC) * PERIOD_SEC


@dataclass(frozen=True, slots=True)
class ProviderScope:
    network: Literal["mainnet", "testnet"]
    provider: Provider
    wallet: str
    capability: Literal["native", "jetton"]

    def __post_init__(self) -> None:
        if self.network != "mainnet" or self.provider not in PHASE_SEC:
            raise ValueError("invalid provider scope")
        if self.capability not in ("native", "jetton"):
            raise ValueError("invalid capability")
        object.__setattr__(
            self, "wallet", canonicalize_ton_address(self.wallet)
        )

    @property
    def key(self) -> str:
        digest = hashlib.sha256(self.wallet.encode("ascii")).hexdigest()
        return (
            'scheduler.ton.progress.'
            f"""{self.network}"""
            '.'
            f"""{self.provider}"""
            '.'
            f"""{self.capability}"""
            '.'
            f"""{digest}"""
        )

    @property
    def advisory_keys(self) -> tuple[int, int]:
        # Independent from the legacy (0xEF0C, 1) lock. Native/jetton
        # capability shares one provider/wallet guard, not a financial
        # lock.
        scope = (
            'efhc.ton.provider:'
            f"""{self.network}"""
            ':'
            f"""{self.provider}"""
            ':'
            f"""{self.wallet}"""
        )
        digest = hashlib.sha256(scope.encode("ascii")).digest()
        return (
            int.from_bytes(digest[:4], "big", signed=True),
            int.from_bytes(digest[4:8], "big", signed=True),
        )


@dataclass(frozen=True, slots=True)
class ProviderProgress:
    window_start: int
    window_end: int
    covered_until: int | None = None
    before_lt: int | None = None
    last_completed_slot: int | None = None
    revision: int = 0

    def validate(self, scope: ProviderScope) -> None:
        def integer(value: int) -> bool:
            return type(value) is int and value >= 0

        if not all(
            integer(v)
            for v in (self.window_start, self.window_end, self.revision)
        ):
            raise ValueError("invalid progress integers")
        if self.window_start >= self.window_end:
            raise ValueError("invalid progress window")
        if self.covered_until is not None and (
            not integer(self.covered_until)
            or self.covered_until > self.window_start
        ):
            raise ValueError("invalid covered boundary")
        if self.before_lt is not None and (
            not integer(self.before_lt)
            or not 0
            < self.before_lt
            < (2**63 if scope.provider == "toncenter" else 2**64)
        ):
            raise ValueError("invalid continuation cursor")
        if self.last_completed_slot is not None and (
            not integer(self.last_completed_slot)
            or latest_due_slot(scope.provider, self.last_completed_slot)
            != self.last_completed_slot
        ):
            raise ValueError("invalid completed slot")

    def encode(self, scope: ProviderScope) -> str:
        self.validate(scope)
        value = json.dumps(
            {"version": 1, "scope": scope.key, **asdict(self)},
            sort_keys=True,
            separators=(",", ":"),
        )
        if len(value) > 2048:
            raise ValueError("progress exceeds app_settings capacity")
        return value

    @classmethod
    def decode(
        cls, scope: ProviderScope, value: str
    ) -> ProviderProgress:
        data = json.loads(value)
        if not isinstance(data, dict):
            raise ValueError("invalid progress schema")
        version = data.pop("version", None)
        if (
            type(version) is not int
            or version != 1
            or data.pop("scope", None) != scope.key
        ):
            raise ValueError("invalid progress schema or scope")
        progress = cls(**data)
        progress.validate(scope)
        return progress

    def resume(
        self, scope: ProviderScope, *, before_lt: int
    ) -> ProviderProgress:
        (
            'Candidate cursor only; caller must persist all scan '
            'outcomes first.'
        )
        self.validate(scope)
        if self.before_lt is not None and before_lt >= self.before_lt:
            raise ValueError("continuation did not advance")
        result = replace(
            self, before_lt=before_lt, revision=self.revision + 1
        )
        result.validate(scope)
        return result

    def complete_isolated_window(
        self, scope: ProviderScope, *, slot: int
    ) -> ProviderProgress:
        (
            'Pure transition for a fully accounted isolated '
            'qualification window.\n\n        Replay the inclusive '
            'upper boundary in the next window; no gap can\n        be '
            'introduced. Caller must prove the entire window and own '
            'the CAS.\n        '
        )
        return self.complete_window(
            scope,
            slot=slot,
            next_window_end=self.window_end * 2 - self.window_start,
        )

    def complete_window(
        self, scope: ProviderScope, *, slot: int, next_window_end: int,
        queued_slice: bool = False,
    ) -> ProviderProgress:
        (
            'Advance one fully accounted window. Caller owns proof and '
            'the CAS.'
        )
        self.validate(scope)
        if (
            self.before_lt is not None
            or self.covered_until not in (None, self.window_start)
            or latest_due_slot(scope.provider, slot) != slot
            or slot <= self.window_end
            or type(next_window_end) is not int
            or next_window_end <= self.window_end
            or (
                self.last_completed_slot is not None
                and (slot < self.last_completed_slot or (
                    slot == self.last_completed_slot and not queued_slice
                ))
            )
        ):
            raise ValueError("invalid completed qualification window")
        next_state = replace(
            self,
            window_start=self.window_end,
            window_end=next_window_end,
            covered_until=self.window_end,
            before_lt=None,
            last_completed_slot=slot,
            revision=self.revision + 1,
        )
        next_state.validate(scope)
        return next_state

    def queued_next_window_end(self, target_end: int) -> int:
        """Continue a proved slice without re-expanding a narrowed range."""
        span = min(self.window_end - self.window_start, 2700)
        if target_end > self.window_end:
            return min(self.window_end + span, target_end)
        return self.window_end + span

    def replay_uncovered(
        self, scope: ProviderScope
    ) -> ProviderProgress:
        (
            'Reset a drained cursor to the original head, not a '
            'coverage claim.'
        )
        self.validate(scope)
        if self.before_lt is None:
            raise ValueError("no continuation to replay")
        result = replace(
            self, before_lt=None, revision=self.revision + 1
        )
        result.validate(scope)
        return result

    def narrow_uncovered_window(
        self, scope: ProviderScope
    ) -> ProviderProgress | None:
        (
            'Retry a saturated interval in smaller pieces without '
            'covering any part.'
        )
        self.validate(scope)
        if self.window_end - self.window_start <= 1:
            return None
        end = (self.window_start + self.window_end) // 2
        result = replace(
            self,
            window_end=end,
            before_lt=None,
            revision=self.revision + 1,
        )
        result.validate(scope)
        return result


def due_provider_slot(
    scope: ProviderScope, progress: ProviderProgress, now_epoch_sec: int
) -> int | None:
    (
        'Coalesce missed slots; a partial scan must not mark a slot '
        'completed.'
    )
    progress.validate(scope)
    slot = latest_due_slot(scope.provider, now_epoch_sec)
    if slot is None or (
        progress.last_completed_slot is not None
        and slot <= progress.last_completed_slot
    ):
        return None
    return slot
