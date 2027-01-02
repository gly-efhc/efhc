"""Cross-process TON HTTP admission, not an SDK or payment implementation.

One durable provider gate is shared by API and scheduler in the same DB.
No request is replayed or authorized here. Each provider has an independent
validated request spacing; independent accounts need no cross-deployment quota.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from uuid import uuid4

from app.core.config_core import Settings, get_settings
from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.crud import ton_request_admission_crud as crud
from app.crud import ton_verification_jobs_crud as queue
from app.domain.ton_provider_schedule import (
    REQUEST_ADMISSION_SEC, Provider, ProviderPassBudget,
    RequestAdmissionClosed,
)

logger = get_logger(__name__)
MAX_WAIT_SEC = 8.0
MIN_REQUEST_START_INTERVAL_MS = 2000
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
    ticket: queue.HttpRequestTicket | None = None


def decide(
    state: GateState, *, now: int, interval: int, interactive: bool,
) -> Decision:
    """Pacing only; technical ticket FIFO is the sole dispatch order."""
    if state.cooldown_until_ms > now:
        return Decision(state, state.cooldown_until_ms - now, True)
    if state.next_ms <= now:
        return Decision(replace(state, next_ms=now + interval), 0)
    return Decision(state, max(50, state.next_ms - now))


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


async def _enqueue(
    provider: Provider, reference: str, deadline: float,
) -> None:
    loop = asyncio.get_running_loop()
    while True:
        remaining = int((deadline - loop.time()) * 1000)
        if remaining <= 0:
            raise TimeoutError("TON request queue deadline")
        async with db_session() as db:
            if await crud.try_lock(db, provider):
                await queue.enqueue_http_ticket(
                    db, provider=provider, reference=reference,
                    wait_ms=min(8000, remaining),
                )
                await db.commit()
                return
            await db.rollback()
        await asyncio.sleep(0.05)


async def _attempt(
    provider: Provider, *, reference: str,
    interactive: bool, authenticated: bool,
) -> Decision:
    # Enqueue and grant share the provider lock so earlier committed
    # ticket IDs cannot be overtaken by a later insertion.
    async with db_session() as db:
        if not await crud.try_lock(db, provider):
            await db.rollback()
            return Decision(GateState(), 100)
        await queue.expire_http_tickets(db, provider=provider)
        pending, ready, quarantine = await queue.http_ticket_ready(
            db, provider=provider, reference=reference,
        )
        if not pending:
            await db.commit()
            raise RequestAdmissionClosed("TON request ticket expired")
        now, raw = await crud.read_state(db, provider)
        prior = GateState.decode(raw)
        interval = provider_interval_ms(
            provider, authenticated=authenticated, config=get_settings(),
        )
        result = decide(
            prior, now=now, interval=interval, interactive=interactive,
        )
        if result.cooldown or result.wait_ms:
            await db.commit()
            return result
        if not ready or quarantine:
            await db.commit()
            return Decision(prior, max(250, quarantine))
        ticket = await queue.grant_http_ticket(
            db, provider=provider, reference=reference, interval_ms=interval,
        )
        if ticket is None:
            await db.commit()
            return Decision(prior, 100)
        await crud.write_state(db, provider, result.state.encode())
        await db.commit()
        return replace(result, ticket=ticket)


async def _cancel_pending(provider: Provider, reference: str) -> None:
    try:
        async with asyncio.timeout(1.0), db_session() as db:
            await queue.cancel_http_ticket(
                db, provider=provider, reference=reference,
            )
            await db.commit()
    except Exception:
        # The DB-clock deadline closes an orphaned pending ticket.
        logger.warning("TON pending ticket cancellation deferred")


async def assert_http_ticket_current(ticket: queue.HttpRequestTicket) -> None:
    """A stale permit must not be used to send request headers."""
    try:
        async with asyncio.timeout(2.0), db_session() as db:
            if not await queue.http_ticket_current(db, ticket):
                raise ProviderAdmissionUnavailable("TON request ticket expired")
    except ProviderAdmissionUnavailable:
        raise
    except Exception as exc:
        raise ProviderAdmissionUnavailable(
            "TON request ticket unavailable"
        ) from exc


def httpx_header_fence(
    ticket: queue.HttpRequestTicket, *,
    check: Callable[[queue.HttpRequestTicket], Awaitable[None]],
) -> Callable[[str, dict[str, object]], Awaitable[None]]:
    """HTTPX/httpcore trace hook, before HTTP/1.1 or HTTP/2 headers are sent."""
    sent = False

    async def trace(name: str, _info: dict[str, object]) -> None:
        nonlocal sent
        if name not in {
            "http11.send_request_headers.started",
            "http2.send_request_headers.started",
        }:
            return
        if sent:
            raise ProviderAdmissionUnavailable("TON request ticket already used")
        await check(ticket)
        sent = True

    return trace


async def admit_provider_request(
    provider: Provider, *, interactive: bool = False,
    authenticated: bool = True, budget: ProviderPassBudget | None = None,
) -> queue.HttpRequestTicket:
    """Wait for an opaque durable FIFO ticket, never store HTTP contents."""
    reference = uuid4().hex
    loop = asyncio.get_running_loop()
    granted = None
    returned = False
    try:
        async with asyncio.timeout(MAX_WAIT_SEC):
            if budget is not None:
                budget.require_admission()
            try:
                await _enqueue(provider, reference, loop.time()+MAX_WAIT_SEC)
            except Exception as exc:
                raise ProviderAdmissionUnavailable(
                    "TON request queue unavailable"
                ) from exc
            while True:
                if budget is not None:
                    budget.require_admission()
                try:
                    decision = await _attempt(
                        provider, reference=reference,
                        interactive=interactive, authenticated=authenticated,
                    )
                except RequestAdmissionClosed:
                    raise
                except Exception as exc:
                    raise ProviderAdmissionUnavailable(
                        "TON request admission unavailable"
                    ) from exc
                if decision.cooldown:
                    raise ProviderCooldownActive(
                        decision.state.cooldown_observed_ms
                    )
                if decision.ticket is not None:
                    granted = decision.ticket
                    if budget is not None:
                        budget.require_admission()
                    returned = True
                    return granted
                if budget is not None and (
                    budget.elapsed + decision.wait_ms / 1000
                    >= REQUEST_ADMISSION_SEC
                ):
                    raise RequestAdmissionClosed(
                        "provider request admission closed"
                    )
                await asyncio.sleep(max(0.05, decision.wait_ms / 1000))
    finally:
        if not returned:
            if granted is not None:
                await asyncio.shield(record_provider_failure(granted))
            else:
                await asyncio.shield(_cancel_pending(provider, reference))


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


async def _finish_request(
    provider: Provider, *, ticket: queue.HttpRequestTicket | None,
    status: int | None, retry_after: str | None,
) -> None:
    # Keep durable provider occupancy until response/exception. Delay
    # from completion (not merely permit issue) conservatively spaces
    # physical starts even when connect/write happens later.
    if status != 429 and ticket is None:
        return
    try:
        async with asyncio.timeout(2.0):
            while True:
                async with db_session() as db:
                    if await crud.try_lock(db, provider):
                        now, raw = await crud.read_state(db, provider)
                        prior = GateState.decode(raw)
                        candidate = prior
                        if ticket is not None and ticket.provider == provider:
                            finished = await queue.finish_http_ticket(
                                db, ticket, status=status,
                            )
                            if finished:
                                candidate = replace(
                                    candidate, next_ms=max(
                                        candidate.next_ms,
                                        now + ticket.interval_ms,
                                    ),
                                )
                        if status == 429:
                            candidate = replace(
                                candidate, cooldown_until_ms=max(
                                    candidate.cooldown_until_ms,
                                    now + cooldown_ms(retry_after),
                                ), cooldown_observed_ms=now,
                            )
                        if candidate != prior:
                            await crud.write_state(
                                db, provider, candidate.encode(),
                            )
                        await db.commit()
                        return
                    await db.rollback()
                await asyncio.sleep(0.1)
    except Exception:
        # An unfinished active ticket fences new starts until its lease
        # expires; don't claim network completion from failed DB writes.
        logger.warning("TON request completion evidence unavailable")


async def record_provider_response(
    provider: Provider, status: int, retry_after: str | None,
    *, ticket: queue.HttpRequestTicket | None = None,
) -> None:
    await _finish_request(
        provider, ticket=ticket, status=status, retry_after=retry_after,
    )


async def record_provider_failure(ticket: queue.HttpRequestTicket) -> None:
    await _finish_request(
        ticket.provider, ticket=ticket, status=None, retry_after=None,
    )
