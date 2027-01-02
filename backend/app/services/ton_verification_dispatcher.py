"""One durable logical financial verification queue.

A job is a read/verify request referencing existing canonical state. It
cannot send a wallet payment, create a ledger entitlement or assert
historical absence. Each selected SDK still uses shared HTTP admission.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Literal

from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.crud import ton_verification_jobs_crud as queue
from app.domain.ton_provider_schedule import (
    PHASE_SEC, Provider, ProviderScope, VerificationSliceBudget,
)

logger = get_logger(__name__)
_RECENT_SECONDS = 2700
_RECENT_SLOT_SECONDS = 900
_DAILY_DISCOVERY_KEY = 'scheduler.ton.daily_discovery'
_JOB_TIMEOUT_SEC = 60
_HINT = re.compile(r'[A-Za-z0-9._:-]{1,128}', re.ASCII)
_live_tasks: set[asyncio.Task] = set()


def _minute(epoch: int) -> int:
    return epoch - epoch % 60


def _direct_reference(
    global_id: int, hint: str | None, epoch: int,
) -> str:
    # The existing client Idempotency-Key is only an untrusted unique
    # wake hint. Hash it, never store or log the header itself. Older
    # clients can coalesce notifications in one server UTC second.
    suffix = (
        hashlib.sha256(hint.encode("ascii")).hexdigest()[:32]
        if isinstance(hint, str) and _HINT.fullmatch(hint)
        else str(epoch)
    )
    return f"{global_id}:{suffix}"


async def enqueue_direct_submission(
    global_id: int, *, submission_hint: str | None = None,
) -> Literal["checked", "pending", "unavailable"]:
    ref = _direct_reference(
        global_id, submission_hint, int(datetime.now(UTC).timestamp()),
    )
    try:
        async with db_session() as db:
            await queue.enqueue(db, kind="deposit_submission", reference=ref)
            await db.commit()
    except Exception:
        logger.warning("TON verification queue unavailable")
        return "unavailable"
    return await dispatch_once(
        wait_for=("deposit_submission", ref),
        kinds=("deposit_submission", "shop_submission"),
    )


async def seed_scheduler_jobs(now: datetime) -> None:
    """Coalesce missed schedules; do not replay every missed timer tick."""
    epoch = int(now.timestamp())
    recent_slot = epoch - epoch % _RECENT_SLOT_SECONDS
    midnight = epoch - epoch % 86400
    retry_slot = epoch - epoch % 600
    async with db_session() as db:
        await queue.enqueue(
            db, kind="provider_recent", reference=str(recent_slot),
            priority=10,
        )
        if not await queue.has_open_job(db, kind='inbox_retry'):
            await queue.enqueue(
                db, kind='inbox_retry', reference=str(retry_slot), priority=10,
            )
        # Daily positive discovery is independent of historical absence
        # proof, preserving older operations even if proof is blocked.
        if not await queue.has_open_job(db, kind="provider_reconcile"):
            await queue.enqueue(
                db, kind="provider_reconcile",
                reference=str(midnight), priority=20,
            )
        for provider, phase in PHASE_SEC.items():
            slot = midnight + phase
            if slot <= epoch and not await queue.has_open_job(
                db, kind="provider_history", required_provider=provider,
            ):
                await queue.enqueue(
                    db, kind="provider_history",
                    reference=f"{provider}:{slot}",
                    required_provider=provider, priority=20,
                )
        await queue.purge_completed(db)
        await db.commit()


async def _check_window(
    provider: Provider, start: int, end: int,
) -> tuple[bool, bool]:
    from app.services import scheduler_maintenance_service as maintenance
    from app.services import watcher_service as watcher

    cfg = get_settings()
    if not cfg.TON_MAIN_WALLET:
        return False, False
    scope = ProviderScope(
        cfg.TON_NETWORK, provider, cfg.TON_MAIN_WALLET, "native",
    )
    budget = VerificationSliceBudget.start()
    async with db_session() as guard:
        if not (await maintenance.try_ton_advisory_lock(
            guard, *scope.advisory_keys,
        )).scalar_one():
            return False, False
        async with db_session() as db:
            stats = await watcher.process_incoming_payments(
                db, limit=cfg.TON_WATCHER_POLL_LIMIT,
                since_utime=start, until_utime=end, provider_only=provider,
                work_budget=budget, positive_only=True,
            )
            await db.commit()
        return (
            watcher.watcher_retry_error(stats) is None,
            bool(stats.get("discovery_window_saturated")),
        )


async def _retry_inbox(provider: Provider) -> bool:
    from app.services import scheduler_maintenance_service as maintenance
    from app.services import watcher_service as watcher

    cfg = get_settings()
    if not cfg.TON_MAIN_WALLET:
        return False
    scope = ProviderScope(
        cfg.TON_NETWORK, provider, cfg.TON_MAIN_WALLET, "native",
    )
    async with db_session() as guard:
        if not (await maintenance.try_ton_advisory_lock(
            guard, *scope.advisory_keys,
        )).scalar_one():
            return False
        async with db_session() as db:
            stats = await watcher.reprocess_unfinished_logs(
                db, limit=20, provider_only=provider,
            )
            await db.commit()
        return watcher.watcher_retry_error(stats) is None


def _discovery_state(raw: str | None, target: int) -> dict[str, int]:
    if raw is None:
        start = max(0, target - 86400)
        return {"target": target, "start": start,
                "end": min(target, start + _RECENT_SECONDS)}
    state = json.loads(raw)
    if (
        not isinstance(state, dict) or set(state) != {"target", "start", "end"}
        or any(type(v) is not int or v < 0 for v in state.values())
        or not state["start"] <= state["end"] <= state["target"]
    ):
        raise ValueError("invalid positive discovery checkpoint")
    if state["target"] > target:
        raise ValueError("stale positive discovery target")
    if state["target"] == target:
        return state
    if state["start"] != state["target"]:
        raise ValueError("earlier positive discovery remains unfinished")
    # Revisit a full prior day once on the next daily launch. A transfer
    # indexed late after the first sweep retains the original contract.
    # Coalesced missed days start at the last completed day minus overlap.
    start = max(0, state["target"] - 86400)
    return {"target": target, "start": start,
            "end": min(target, start + _RECENT_SECONDS)}


async def _daily_positive_slice(
    provider: Provider, target: int,
) -> tuple[bool, bool]:
    from app.crud import scheduler_maintenance_crud as progress

    async with db_session() as db:
        raw = (await progress.read_ton_provider_progress(
            db, _DAILY_DISCOVERY_KEY,
        )).scalar_one_or_none()
    state = _discovery_state(raw, target)
    if state["start"] == target:
        return True, False
    checked, saturated = await _check_window(
        provider, state["start"], state["end"],
    )
    if checked:
        state["start"] = state["end"]
        state["end"] = min(target, state["start"] + _RECENT_SECONDS)
    elif saturated and state["end"] - state["start"] > 1:
        state["end"] = (state["start"] + state["end"]) // 2
    else:
        return False, False
    # Discovery checkpoint only: never advance native/jetton proof or
    # infer a missing transaction. On a lost CAS, replay safely next time.
    async with db_session() as db:
        changed = await progress.compare_set_ton_provider_progress(
            db, _DAILY_DISCOVERY_KEY, raw,
            json.dumps(state, sort_keys=True, separators=(",", ":")),
        )
        await db.commit()
    return bool(changed and state["start"] == target), bool(changed)


def _delay(job: queue.TonVerificationJob, *, progressed: bool = False) -> int:
    if progressed:
        return 2
    if job.kind in ("provider_history", "provider_reconcile"):
        return min(3600, 60 * 2 ** min(job.attempt_count, 6))
    if job.kind == "shop_submission" and (
        job.priority > 0 or job.attempt_count >= 4
    ):
        return 600
    if job.kind in ("provider_recent", "inbox_retry"):
        return min(300, 15 * 2 ** min(job.attempt_count, 5))
    return min(300, 3 * 2 ** min(job.attempt_count, 7))


async def _run_lease(
    job: queue.TonVerificationJob,
) -> Literal["checked", "pending"]:
    done = progressed = False
    reply: Literal["checked", "pending"] = "pending"
    try:
        async with asyncio.timeout(_JOB_TIMEOUT_SEC):
            async with db_session() as db:
                if not await queue.lease_current(
                    db, job_id=job.id, lease_token=job.lease_token,
                ):
                    return "pending"
            provider = job.leased_provider
            if job.kind == "deposit_submission":
                from app.services.direct_deposit_verification_service import (
                    verify_queued_direct_submission,
                )
                gid, _hint = job.reference.split(":")
                submitted_at = job.created_at
                outcome = await verify_queued_direct_submission(
                    int(gid), provider, submitted_at=submitted_at,
                )
                if outcome == "settled":
                    done = True
                    reply = "checked"
                elif outcome == "checked_no_new":
                    reply = "checked"
                    # A fully performed owner lookup is not a payment
                    # confirmation. Continue fresh checks for 45min;
                    # historical recovery remains responsible after.
                    done = (
                        datetime.now(UTC) - submitted_at
                    ).total_seconds() >= _RECENT_SECONDS
            elif job.kind == "shop_submission":
                from app.services.shop_submission_service import (
                    verify_queued_shop_submission,
                )
                done = await verify_queued_shop_submission(
                    int(job.reference), provider,
                    interactive=job.priority == 0 and job.attempt_count <= 4,
                )
            elif job.kind == "payout_verification":
                from app.services.admin.admin_withdrawals_service import (
                    verify_queued_payout,
                )
                done = await verify_queued_payout(int(job.reference), provider)
            elif job.kind == "provider_history":
                from app.services.watcher_service import (
                    run_queued_history_slice,
                )

                pinned, slot = job.reference.split(":")
                if pinned != provider:
                    raise ValueError("historical provider mismatch")
                done, progressed = await run_queued_history_slice(
                    provider, int(slot),
                )
            elif job.kind == "provider_recent":
                slot = int(job.reference)
                done, _ = await _check_window(
                    provider, slot - _RECENT_SECONDS, slot,
                )
            elif job.kind == "inbox_retry":
                done = await _retry_inbox(provider)
            elif job.kind == "provider_reconcile":
                done, progressed = await _daily_positive_slice(
                    provider, int(job.reference),
                )
            else:
                raise ValueError("unknown verification job")
    except asyncio.CancelledError:
        # Durable lease expires if process stops; no second Send.
        raise
    except Exception as exc:
        logger.warning(
            "TON queued verification deferred: %s", type(exc).__name__,
        )
    try:
        async with db_session() as db:
            if done:
                transitioned = await queue.finish(
                    db, job_id=job.id, lease_token=job.lease_token,
                )
            else:
                transitioned = await queue.retry(
                    db, job_id=job.id, lease_token=job.lease_token,
                    delay_seconds=_delay(job, progressed=progressed),
                    next_provider=(
                        ('tonapi' if job.leased_provider == 'toncenter'
                         else 'toncenter')
                        if job.required_provider is None and not progressed
                        else None
                    ),
                )
            await db.commit()
        if not transitioned:
            return "pending"
    except Exception:
        logger.warning("TON verification queue transition deferred")
        return "pending"
    return reply


def _track(task: asyncio.Task) -> None:
    _live_tasks.add(task)
    task.add_done_callback(_live_tasks.discard)


async def _claim_and_start(
    kinds: tuple[queue.JobKind, ...] | None,
) -> list[tuple[queue.TonVerificationJob, asyncio.Task]]:
    try:
        async with db_session() as db:
            jobs = [
                await queue.claim_next(db, provider="toncenter", kinds=kinds),
                await queue.claim_next(db, provider="tonapi", kinds=kinds),
            ]
            await db.commit()
    except Exception:
        logger.warning("TON verification dispatcher unavailable")
        return []
    started = []
    for job in jobs:
        if job is not None:
            task = asyncio.create_task(_run_lease(job))
            _track(task)
            started.append((job, task))
    return started


async def dispatch_once(
    *, wait_for: tuple[str, str] | None = None,
    kinds: tuple[queue.JobKind, ...] | None = None,
) -> Literal["checked", "pending"]:
    """Claim Center first, then the independent compatible TonAPI slot."""
    for job, task in await _claim_and_start(kinds):
        if wait_for == (job.kind, job.reference):
            # Durable lease remains owned even if the client leaves.
            return await asyncio.shield(task)
    return "pending"


async def run_dispatch_loop(stop: asyncio.Event) -> None:
    last_seed = -1
    while not stop.is_set():
        try:
            now = datetime.now(UTC)
            epoch = int(now.timestamp())
            slot = epoch - epoch % 300
            if slot != last_seed:
                await seed_scheduler_jobs(now)
                last_seed = slot
            await dispatch_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("TON verification dispatch deferred")
        try:
            await asyncio.wait_for(stop.wait(), timeout=5.0)
        except TimeoutError:
            pass


async def dispatch_scheduler_tick(
    *, kinds: tuple[queue.JobKind, ...] | None = None, seed: bool = True,
) -> None:
    """Finite runtime; isolated TEST may drain only authorized kinds."""
    if seed:
        if kinds is not None:
            raise ValueError('scoped verification cannot seed broad jobs')
        await seed_scheduler_jobs(datetime.now(UTC))
    else:
        async with db_session() as db:
            await queue.purge_completed(db)
            await db.commit()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 120.0
    for _ in range(4):
        if deadline - loop.time() < _JOB_TIMEOUT_SEC:
            break
        started = await _claim_and_start(kinds)
        if not started:
            break
        _, pending = await asyncio.wait(
            [task for _job, task in started],
            timeout=max(0.0, deadline - loop.time()),
        )
        if pending:
            break
