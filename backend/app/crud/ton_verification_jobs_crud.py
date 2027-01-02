"""Short transactional queue operations, never provider calls or settlement."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from typing import Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.ton_provider_schedule import Provider

JobKind = Literal[
    "shop_submission", "deposit_submission", "payout_verification",
    "provider_recent", "provider_history", "provider_reconcile", "inbox_retry",
]
KINDS = {
    "shop_submission", "deposit_submission", "payout_verification",
    "provider_recent", "provider_history", "provider_reconcile", "inbox_retry",
}
_ID = re.compile(r"[1-9][0-9]{0,18}", re.ASCII)
_SUBMISSION_REF = re.compile(r"[0-9a-f]{32}", re.ASCII)
_MAX_ID = 2**63 - 1


@dataclass(frozen=True)
class TonVerificationJob:
    id: int
    kind: JobKind
    reference: str
    required_provider: Provider | None
    leased_provider: Provider
    lease_token: UUID
    attempt_count: int
    priority: int
    lease_until: datetime
    created_at: datetime


def _provider(provider: str) -> None:
    if provider not in ("tonapi", "toncenter"):
        raise ValueError("unknown verification provider")


def _numeric_reference(reference: str) -> bool:
    return bool(_ID.fullmatch(reference)) and int(reference) <= _MAX_ID


def _validate_job(
    kind: str, reference: str, required_provider: Provider | None,
    priority: int,
) -> None:
    if type(kind) is not str or kind not in KINDS or type(reference) is not str:
        raise ValueError("invalid verification job")
    if type(priority) is not int or priority not in (0, 10, 20):
        raise ValueError("invalid verification priority")
    if required_provider is not None:
        _provider(required_provider)
    if kind == "provider_history":
        provider, separator, slot = reference.partition(":")
        if (separator != ":" or provider != required_provider
                or required_provider is None or not _numeric_reference(slot)):
            raise ValueError("invalid provider-history reference")
    elif kind == "deposit_submission":
        owner, separator, slot = reference.partition(":")
        if (separator != ":" or not _numeric_reference(owner)
                or not (_numeric_reference(slot) or _SUBMISSION_REF.fullmatch(slot))):
            raise ValueError("invalid deposit reference")
    elif (not _numeric_reference(reference)
          or (kind in ("provider_recent", "provider_reconcile", "inbox_retry")
              and required_provider is not None)):
        raise ValueError("invalid verification reference")


def _fence(job_id: int, lease_token: UUID) -> None:
    if (type(job_id) is not int or not 0 < job_id <= _MAX_ID
            or not isinstance(lease_token, UUID)):
        raise ValueError("invalid verification lease")


async def enqueue(
    db: AsyncSession, *, kind: JobKind, reference: str,
    required_provider: Provider | None = None, priority: int = 0,
) -> bool:
    """Insert one canonical ref; only pending normal→live promotion changes it."""
    _validate_job(kind, reference, required_provider, priority)
    result = await db.execute(text("""
        INSERT INTO efhc_core.ton_verification_jobs AS q
            (kind, reference, required_provider, priority)
        VALUES (:kind, :reference, :provider, :priority)
        ON CONFLICT (kind, reference) DO UPDATE
        SET priority=0, due_at=LEAST(q.due_at,clock_timestamp()),
            updated_at=clock_timestamp()
        WHERE q.state='pending' AND q.priority=10 AND EXCLUDED.priority=0
          AND q.required_provider IS NOT DISTINCT FROM EXCLUDED.required_provider
        RETURNING id
    """), {
        "kind": kind, "reference": reference,
        "provider": required_provider, "priority": priority,
    })
    return result.scalar_one_or_none() is not None


async def has_open_job(
    db: AsyncSession, *, kind: JobKind,
    required_provider: Provider | None = None,
) -> bool:
    """Check exact scope to coalesce scheduled work while it is unfinished."""
    if type(kind) is not str or kind not in KINDS:
        raise ValueError("invalid verification job")
    if required_provider is not None:
        _provider(required_provider)
    if ((kind == "provider_history" and required_provider is None)
            or (kind in ("provider_recent", "provider_reconcile", "inbox_retry")
                and required_provider is not None)):
        raise ValueError("invalid verification scope")
    result = await db.execute(text("""
        SELECT EXISTS(
            SELECT 1 FROM efhc_core.ton_verification_jobs
            WHERE kind=:kind AND state IN ('pending','leased')
              AND required_provider IS NOT DISTINCT FROM CAST(:provider AS varchar)
        )
    """), {"kind": kind, "provider": required_provider})
    return bool(result.scalar_one())


async def claim_next(
    db: AsyncSession, *, provider: Provider, lease_seconds: int = 120,
    kinds: tuple[JobKind, ...] | None = None,
) -> TonVerificationJob | None:
    """Claim in a short transaction; commit before any external work.

    Both providers share the brief claim lock, but can hold independent
    leases. A competing claim returns None rather than blocking. At most
    two expired leases can exist. CAS uses the DB clock and a new UUID.
    """
    _provider(provider)
    if kinds is not None and (
        type(kinds) is not tuple or not kinds
        or any(type(kind) is not str or kind not in KINDS for kind in kinds)
        or len(set(kinds)) != len(kinds)
    ):
        raise ValueError("invalid verification claim scope")
    if type(lease_seconds) is not int or not 1 <= lease_seconds <= 120:
        raise ValueError("invalid verification lease duration")
    admitted = await db.execute(text(
        "SELECT pg_try_advisory_xact_lock(198713, 0)"
    ))
    if not admitted.scalar_one():
        return None
    await db.execute(text("""
        WITH expired AS (
            SELECT id FROM efhc_core.ton_verification_jobs
            WHERE kind<>'http_request' AND state='leased' AND lease_until<=clock_timestamp()
            FOR UPDATE SKIP LOCKED
        )
        UPDATE efhc_core.ton_verification_jobs q
        SET state='pending', leased_provider=NULL, lease_token=NULL,
            lease_until=NULL, updated_at=clock_timestamp()
        FROM expired WHERE q.id=expired.id
    """))
    token = uuid4()
    result = await db.execute(text("""
        WITH candidate AS (
            SELECT q.id
            FROM efhc_core.ton_verification_jobs q
            WHERE q.kind<>'http_request' AND q.state='pending' AND q.due_at<=clock_timestamp()
              AND (q.required_provider IS NULL OR q.required_provider=:provider)
              AND (:all_kinds OR q.kind=ANY(CAST(:kinds AS varchar[])))
              AND (q.preferred_provider IS NULL OR q.preferred_provider=:provider
                   OR q.due_at+INTERVAL '10 seconds'<=clock_timestamp())
              AND NOT EXISTS (
                SELECT 1 FROM efhc_core.ton_verification_jobs active
                WHERE active.kind<>'http_request' AND active.state='leased' AND active.leased_provider=:provider
              )
            ORDER BY GREATEST(0, q.priority - 10 * FLOOR(
                EXTRACT(EPOCH FROM (clock_timestamp()-q.created_at))/300
            )), q.created_at, q.due_at, q.id
            LIMIT 1 FOR UPDATE SKIP LOCKED
        )
        UPDATE efhc_core.ton_verification_jobs q
        SET state='leased', leased_provider=:provider, lease_token=:token,
            preferred_provider=NULL, lease_until=clock_timestamp()+CAST(:seconds AS integer)*INTERVAL '1 second',
            updated_at=clock_timestamp(), attempt_count=q.attempt_count+1
        FROM candidate
        WHERE q.id=candidate.id
        RETURNING q.id,q.kind,q.reference,q.required_provider,q.leased_provider,
                  q.lease_token,q.attempt_count,q.priority,q.lease_until,q.created_at
    """), {"provider": provider, "token": token, "seconds": lease_seconds,
           "all_kinds": kinds is None, "kinds": list(kinds or ())})
    row = result.mappings().one_or_none()
    if row is None:
        return None
    return TonVerificationJob(
        id=int(row["id"]), kind=cast(JobKind, row["kind"]),
        reference=str(row["reference"]),
        required_provider=cast(Provider | None, row["required_provider"]),
        leased_provider=cast(Provider, row["leased_provider"]),
        lease_token=UUID(str(row["lease_token"])),
        attempt_count=int(row["attempt_count"]), priority=int(row["priority"]),
        lease_until=cast(datetime, row["lease_until"]),
        created_at=cast(datetime, row["created_at"]),
    )


async def lease_current(
    db: AsyncSession, *, job_id: int, lease_token: UUID,
) -> bool:
    """Read the exact unexpired fence; do not keep a transaction over I/O."""
    _fence(job_id, lease_token)
    result = await db.execute(text("""
        SELECT EXISTS(
            SELECT 1 FROM efhc_core.ton_verification_jobs
            WHERE id=:id AND kind<>'http_request' AND state='leased' AND lease_token=:token
              AND lease_until>clock_timestamp()
        )
    """), {"id": job_id, "token": lease_token})
    return bool(result.scalar_one())


async def finish(
    db: AsyncSession, *, job_id: int, lease_token: UUID,
) -> bool:
    """Only the current, unexpired lease can complete queue work."""
    _fence(job_id, lease_token)
    result = await db.execute(text("""
        UPDATE efhc_core.ton_verification_jobs
        SET state='done', leased_provider=NULL, lease_token=NULL,
            lease_until=NULL, finished_at=clock_timestamp(),
            updated_at=clock_timestamp()
        WHERE id=:id AND kind<>'http_request' AND state='leased' AND lease_token=:token
          AND lease_until>clock_timestamp()
        RETURNING id
    """), {"id": job_id, "token": lease_token})
    return result.scalar_one_or_none() is not None


async def retry(
    db: AsyncSession, *, job_id: int, lease_token: UUID,
    delay_seconds: int = 6, next_provider: Provider | None = None,
) -> bool:
    """Release the exact unexpired lease and persist the next due time."""
    _fence(job_id, lease_token)
    if type(delay_seconds) is not int or not 1 <= delay_seconds <= 86400:
        raise ValueError("invalid verification retry delay")
    if next_provider is not None:
        _provider(next_provider)
    result = await db.execute(text("""
        UPDATE efhc_core.ton_verification_jobs
        SET state='pending', leased_provider=NULL, lease_token=NULL,
            lease_until=NULL,
            preferred_provider=CASE WHEN required_provider IS NULL
                THEN CAST(:next_provider AS varchar) ELSE NULL END,
            due_at=clock_timestamp()+CAST(:seconds AS integer)*INTERVAL '1 second',
            updated_at=clock_timestamp()
        WHERE id=:id AND kind<>'http_request' AND state='leased' AND lease_token=:token
          AND lease_until>clock_timestamp()
        RETURNING id
    """), {"id": job_id, "token": lease_token, "seconds": delay_seconds,
           "next_provider": next_provider})
    return result.scalar_one_or_none() is not None


async def purge_completed(db: AsyncSession) -> int:
    """Queue retention only. Never delete pending or financial records."""
    await expire_http_tickets(db)
    result = await db.execute(text("""
        WITH removed AS (
            DELETE FROM efhc_core.ton_verification_jobs
            WHERE state='done' AND finished_at<clock_timestamp()-INTERVAL '48 hours'
            RETURNING 1
        )
        SELECT count(*) FROM removed
    """))
    return int(result.scalar_one())


@dataclass(frozen=True)
class HttpRequestTicket:
    """Opaque physical permission; never contains the request itself."""
    reference: str
    provider: Provider
    token: UUID
    interval_ms: int


async def enqueue_http_ticket(
    db: AsyncSession, *, provider: Provider, reference: str, wait_ms: int,
) -> None:
    """Caller holds short provider admission lock; commit before waiting."""
    _provider(provider)
    if not _SUBMISSION_REF.fullmatch(reference) or not 1 <= wait_ms <= 8000:
        raise ValueError("invalid HTTP ticket")
    await db.execute(text("""
        INSERT INTO efhc_core.ton_verification_jobs
            (kind,reference,required_provider,priority,request_deadline)
        VALUES ('http_request',:ref,:provider,0,
                clock_timestamp()+CAST(:wait AS integer)*INTERVAL '1 millisecond')
    """), {"ref": reference, "provider": provider, "wait": wait_ms})


async def expire_http_tickets(
    db: AsyncSession, *, provider: Provider | None = None,
) -> None:
    """Expired permits never recreate the original request or payment."""
    if provider is not None:
        _provider(provider)
    await db.execute(text("""
        WITH expired AS (
            SELECT id,state FROM efhc_core.ton_verification_jobs
             WHERE kind='http_request'
               AND (CAST(:provider AS varchar) IS NULL OR required_provider=:provider)
               AND ((state='pending' AND request_deadline<=clock_timestamp())
                    OR (state='leased' AND lease_until<=clock_timestamp()))
             FOR UPDATE SKIP LOCKED
        )
        UPDATE efhc_core.ton_verification_jobs q
           SET state='done',leased_provider=NULL,lease_token=NULL,
               lease_until=NULL,finished_at=clock_timestamp(),
               updated_at=clock_timestamp(),
               technical_outcome=CASE WHEN expired.state='pending'
                   THEN 'expired' ELSE 'unknown_after_admission' END
          FROM expired WHERE q.id=expired.id
    """), {"provider": provider})


async def http_ticket_ready(
    db: AsyncSession, *, provider: Provider, reference: str,
) -> tuple[bool, bool, int]:
    """Pending/current and oldest *committed* compatible ticket."""
    result = await db.execute(text("""
        SELECT q.state='pending' AND q.request_deadline>clock_timestamp(),
               q.id=(SELECT min(id) FROM efhc_core.ton_verification_jobs
                     WHERE kind='http_request' AND state='pending'
                       AND required_provider=:provider
                       AND request_deadline>clock_timestamp())
               AND NOT EXISTS (SELECT 1 FROM efhc_core.ton_verification_jobs
                     WHERE kind='http_request' AND state='leased'
                       AND required_provider=:provider),
               COALESCE((SELECT MAX(GREATEST(0, CEIL(EXTRACT(EPOCH FROM (
                   finished_at+http_interval_ms*INTERVAL '1 millisecond'
                   -clock_timestamp()))*1000)))::bigint
                   FROM efhc_core.ton_verification_jobs
                   WHERE kind='http_request' AND required_provider=:provider
                     AND technical_outcome='unknown_after_admission'
                     AND finished_at>clock_timestamp()-INTERVAL '10 seconds'),0)
          FROM efhc_core.ton_verification_jobs q
         WHERE q.kind='http_request' AND q.reference=:ref
           AND q.required_provider=:provider
    """), {"provider": provider, "ref": reference})
    row = result.one_or_none()
    return (bool(row[0]), bool(row[1]), int(row[2])) if row is not None else (False, False, 0)


async def grant_http_ticket(
    db: AsyncSession, *, provider: Provider, reference: str, interval_ms: int,
) -> HttpRequestTicket | None:
    """Atomic FIFO grant under the same short provider gate lock."""
    token = uuid4()
    result = await db.execute(text("""
        UPDATE efhc_core.ton_verification_jobs q
           SET state='leased',leased_provider=:provider,lease_token=:token,
               lease_until=clock_timestamp()+INTERVAL '60 seconds',
               technical_outcome='admitted',http_interval_ms=:interval,
               attempt_count=1,updated_at=clock_timestamp()
         WHERE kind='http_request' AND reference=:ref
           AND required_provider=:provider AND state='pending'
           AND request_deadline>clock_timestamp()
           AND id=(SELECT min(id) FROM efhc_core.ton_verification_jobs
                   WHERE kind='http_request' AND state='pending'
                     AND required_provider=:provider
                     AND request_deadline>clock_timestamp())
           AND NOT EXISTS (SELECT 1 FROM efhc_core.ton_verification_jobs
                   WHERE kind='http_request' AND state='leased'
                     AND required_provider=:provider)
           AND NOT EXISTS (SELECT 1 FROM efhc_core.ton_verification_jobs
                   WHERE kind='http_request' AND required_provider=:provider
                     AND technical_outcome='unknown_after_admission'
                     AND finished_at+http_interval_ms*INTERVAL '1 millisecond'>clock_timestamp())
         RETURNING id
    """), {"provider": provider, "ref": reference,
           "interval": interval_ms, "token": token})
    if result.scalar_one_or_none() is None:
        return None
    return HttpRequestTicket(reference, provider, token, interval_ms)


async def cancel_http_ticket(
    db: AsyncSession, *, provider: Provider, reference: str,
) -> None:
    """Only unadmitted work may be cancelled as never transmitted."""
    await db.execute(text("""
        UPDATE efhc_core.ton_verification_jobs
           SET state='done',technical_outcome='cancelled',
               finished_at=clock_timestamp(),updated_at=clock_timestamp()
         WHERE kind='http_request' AND reference=:ref
           AND required_provider=:provider AND state='pending'
    """), {"provider": provider, "ref": reference})


async def http_ticket_current(
    db: AsyncSession, ticket: HttpRequestTicket,
) -> bool:
    result = await db.execute(text("""
        SELECT EXISTS (SELECT 1 FROM efhc_core.ton_verification_jobs
         WHERE kind='http_request' AND reference=:ref
           AND required_provider=:provider AND state='leased'
           AND lease_token=:token AND lease_until>clock_timestamp()+INTERVAL '2 seconds')
    """), {"ref": ticket.reference, "provider": ticket.provider,
           "token": ticket.token})
    return bool(result.scalar_one())


async def finish_http_ticket(
    db: AsyncSession, ticket: HttpRequestTicket, *, status: int | None,
) -> bool:
    """Response/exception evidence only, never a financial outcome."""
    if status is not None and (type(status) is not int or not 100 <= status <= 599):
        raise ValueError("invalid HTTP status")
    result = await db.execute(text("""
        UPDATE efhc_core.ton_verification_jobs
           SET state='done',leased_provider=NULL,lease_token=NULL,
               lease_until=NULL,finished_at=clock_timestamp(),
               updated_at=clock_timestamp(),
               technical_outcome=:outcome,http_status=:status
         WHERE kind='http_request' AND reference=:ref
           AND required_provider=:provider AND state='leased'
           AND lease_token=:token AND lease_until>clock_timestamp()
         RETURNING id
    """), {"ref": ticket.reference, "provider": ticket.provider,
           "token": ticket.token, "status": status,
           "outcome": "completed" if status is not None else "failed"})
    return result.scalar_one_or_none() is not None
