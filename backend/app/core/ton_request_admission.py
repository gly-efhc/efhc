"""Cross-process TON HTTP admission, not an SDK or payment implementation.

One durable provider gate is shared by API and scheduler in the same DB.
No request is replayed or authorized here. Each provider has an independent
validated request spacing; independent accounts need no cross-deployment quota.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from app.core.config_core import Settings, get_settings
from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.crud import ton_request_admission_crud as crud
from app.domain.ton_provider_schedule import (
    REQUEST_ADMISSION_SEC, Provider, ProviderPassBudget,
    RequestAdmissionClosed,
)

logger = get_logger(__name__)
MAX_WAIT_SEC = 8.0
MIN_REQUEST_START_INTERVAL_MS = 2000
PRIORITY_MS = 3000
FAIRNESS_MS = 5000
BACKGROUND_TTL_MS = 10000
DEFAULT_COOLDOWN_MS = 30000
MAX_COOLDOWN_MS = 86400000


class ProviderAdmissionUnavailable(RuntimeError):
    """No trusted shared admission state; upstream request denied."""


class ProviderCooldownActive(RuntimeError):
    """A prior actual HTTP 429 has reserved a shared cooldown."""
    status = 429

    def __init__(self, observed_ms: int) -> None:
        super().__init__("TON provider cooldown active")
        self.observed_at = datetime.fromtimestamp(observed_ms / 1000, UTC)


@dataclass(frozen=True)
class GateState:
    next_ms: int = 0
    cooldown_until_ms: int = 0
    cooldown_observed_ms: int = 0
    priority_until_ms: int = 0
    background_since_ms: int = 0
    background_until_ms: int = 0

    @classmethod
    def decode(cls, raw: str | None) -> GateState:
        if raw is None:
            return cls()
        value = json.loads(raw)
        if not isinstance(value, dict) or set(value) != set(asdict(cls())):
            raise ValueError("invalid TON admission state")
        if any(
            type(v) is not int or not 0 <= v < 2**63
            for v in value.values()
        ):
            raise ValueError("invalid TON admission timestamp")
        result = cls(**value)
        if (result.cooldown_until_ms and not (
            0 < result.cooldown_observed_ms <= result.cooldown_until_ms
        )):
            raise ValueError("invalid TON cooldown evidence")
        return result

    def encode(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))


@dataclass(frozen=True)
class Decision:
    state: GateState
    wait_ms: int
    cooldown: bool = False


def decide(
    state: GateState, *, now: int, interval: int, interactive: bool
) -> Decision:
    """Interactive preference bounded by one due background grant."""
    if state.cooldown_until_ms > now:
        return Decision(state, state.cooldown_until_ms - now, True)
    if state.background_until_ms <= now:
        state = replace(state, background_since_ms=0, background_until_ms=0)
    if interactive:
        if state.priority_until_ms <= now + 1000:
            state = replace(state, priority_until_ms=now + PRIORITY_MS)
    else:
        if not state.background_since_ms:
            state = replace(state, background_since_ms=now)
        if state.background_until_ms <= now + 1000:
            state = replace(state, background_until_ms=now + BACKGROUND_TTL_MS)
    background_due = bool(
        state.background_since_ms
        and now - state.background_since_ms >= FAIRNESS_MS
    )
    if state.next_ms <= now and (
        (interactive and not background_due)
        or (not interactive and (
            state.priority_until_ms <= now or background_due
        ))
    ):
        if not interactive:
            state = replace(
                state, background_since_ms=0, background_until_ms=0,
            )
        return Decision(replace(state, next_ms=now + interval), 0)
    wait = max(50, state.next_ms - now)
    if not interactive and not background_due:
        wait = max(wait, min(
            state.priority_until_ms, state.background_since_ms + FAIRNESS_MS,
        ) - now)
    elif interactive and background_due:
        # The due background waiter can consume exactly one grant.
        wait = max(wait, min(250, state.background_until_ms - now))
    return Decision(state, wait)


def provider_interval_ms(
    provider: Provider, *, authenticated: bool, config: Settings
) -> int:
    if provider == "tonapi":
        configured = config.TON_API_REQUEST_INTERVAL_MS
        default, anonymous_floor = MIN_REQUEST_START_INTERVAL_MS, 5000
    else:
        configured = config.TONCENTER_REQUEST_INTERVAL_MS
        default, anonymous_floor = MIN_REQUEST_START_INTERVAL_MS, 1250
    # Only a deliberately different legacy setting is inherited. The
    # old shared default of 2500 must not throttle independent accounts.
    legacy = config.TON_PROVIDER_REQUEST_INTERVAL_MS
    interval = configured if configured is not None else (
        legacy if legacy != 2500 else default
    )
    return max(
        MIN_REQUEST_START_INTERVAL_MS,
        interval,
        default if authenticated else anonymous_floor,
    )


async def _attempt(
    provider: Provider, *, interactive: bool, authenticated: bool
) -> Decision:
    # Lock only short database work. Never sleep or perform HTTP here.
    async with db_session() as db:
        if not await crud.try_lock(db, provider):
            await db.rollback()
            return Decision(GateState(), 100)
        now, raw = await crud.read_state(db, provider)
        prior = GateState.decode(raw)
        result = decide(
            prior, now=now, interval=provider_interval_ms(
                provider, authenticated=authenticated, config=get_settings(),
            ), interactive=interactive,
        )
        if result.state != prior:
            await crud.write_state(db, provider, result.state.encode())
        await db.commit()
        return result


async def admit_provider_request(
    provider: Provider, *, interactive: bool = False,
    authenticated: bool = True, budget: ProviderPassBudget | None = None,
) -> None:
    """Acquire one HTTP start, bounded by 8s and the pass budget."""
    async with asyncio.timeout(MAX_WAIT_SEC):
        while True:
            if budget is not None:
                budget.require_admission()
            try:
                decision = await _attempt(
                    provider, interactive=interactive,
                    authenticated=authenticated,
                )
            except Exception as exc:
                raise ProviderAdmissionUnavailable(
                    "TON request admission unavailable"
                ) from exc
            if decision.cooldown:
                # Do not probe, retry or prolong a live cooldown.
                raise ProviderCooldownActive(
                    decision.state.cooldown_observed_ms
                )
            if not decision.wait_ms:
                if budget is not None:
                    budget.require_admission()
                return
            if budget is not None and (
                budget.elapsed + decision.wait_ms / 1000
                >= REQUEST_ADMISSION_SEC
            ):
                raise RequestAdmissionClosed(
                    "provider request admission closed"
                )
            await asyncio.sleep(decision.wait_ms / 1000)


def cooldown_ms(retry_after: str | None) -> int:
    """Bounded Retry-After parser; no retry is started by this module."""
    if not isinstance(retry_after, str):
        return DEFAULT_COOLDOWN_MS
    try:
        if retry_after.isascii() and retry_after.isdecimal():
            if len(retry_after) > 9:
                return MAX_COOLDOWN_MS
            delay = int(retry_after) * 1000
        else:
            stamp = parsedate_to_datetime(retry_after)
            if stamp.utcoffset() is None:
                return DEFAULT_COOLDOWN_MS
            delay = int((stamp - datetime.now(UTC)).total_seconds() * 1000)
        return min(MAX_COOLDOWN_MS, max(DEFAULT_COOLDOWN_MS, delay))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_COOLDOWN_MS


async def record_provider_response(
    provider: Provider, status: int, retry_after: str | None,
) -> None:
    """Persist cooldown only from an actual rate-limited response."""
    if status != 429:
        return
    try:
        async with asyncio.timeout(2.0):
            while True:
                async with db_session() as db:
                    if await crud.try_lock(db, provider):
                        now, raw = await crud.read_state(db, provider)
                        prior = GateState.decode(raw)
                        candidate = replace(
                            prior, cooldown_until_ms=max(
                                prior.cooldown_until_ms,
                                now + cooldown_ms(retry_after),
                            ), cooldown_observed_ms=now,
                        )
                        if candidate != prior:
                            await crud.write_state(
                                db, provider, candidate.encode()
                            )
                        await db.commit()
                        return
                    await db.rollback()
                await asyncio.sleep(0.1)
    except Exception:
        # Keep the original provider failure intact; do not reveal any
        # request/response details. A failed DB gate will not admit HTTP.
        logger.warning("TON provider cooldown persistence unavailable")
