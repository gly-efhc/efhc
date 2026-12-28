"""Owner-authorized 30-day free checkpoint and canonical paid export reservation."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from secrets import token_hex

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.database_core import db_session
from app.models.journal_export_models import UserJournalExportCheckpoint
from app.services import transactions_service as bank

_CHECKPOINT = UserJournalExportCheckpoint
_LEASE = timedelta(minutes=5)
_FREE_PERIOD = timedelta(days=30)
_COST = Decimal("1.00000000")
_ZERO = Decimal("0.00000000")
_HOLD_REASON = "journal_export_hold"
_REFUND_REASON = "journal_export_refund"


class ExportBusy(RuntimeError):
    """A different file is already being prepared or transferred."""


class ExportPaymentRequired(RuntimeError):
    def __init__(self, next_free_at: datetime) -> None:
        super().__init__("JOURNAL_EXPORT_PAYMENT_REQUIRED")
        self.next_free_at = next_free_at


class ExportFundsUnavailable(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ExportClaim:
    global_id: int
    claim_id: str
    paid: bool


def _key(global_id: int, claim_id: str) -> str:
    return f"journal_export:{global_id}:{claim_id}"


def _next_free(row: UserJournalExportCheckpoint) -> datetime | None:
    return row.last_free_at + _FREE_PERIOD if row.last_free_at is not None else None


async def read_export_policy(global_id: int) -> tuple[bool, datetime | None]:
    async with db_session() as db:
        row = await db.get(_CHECKPOINT, global_id)
        next_free = _next_free(row) if row is not None else None
        return next_free is None or next_free <= datetime.now(UTC), next_free


async def _mark_hold(db, row: UserJournalExportCheckpoint, state: str) -> None:
    if not row.paid:
        return
    key = _key(row.global_id, row.claim_id)
    for part, balance in ((row.reserved_bonus, "bonus"), (row.reserved_main, "main")):
        if part > _ZERO:
            await bank.append_transfer_meta_by_idempotency_key(
                db, idempotency_key=f"{key}:{balance}",
                meta={"journal_export_state": state},
            )
            await bank.append_transfer_meta_by_idempotency_key(
                db, idempotency_key=f"mirror:{key}:{balance}",
                meta={"journal_export_state": state},
            )


async def _release(db, row: UserJournalExportCheckpoint) -> None:
    if row.paid:
        key = _key(row.global_id, row.claim_id)
        if row.reserved_bonus > _ZERO:
            await bank.credit_user_bonus_from_bank_nocommit(
                db, global_id=row.global_id, amount=row.reserved_bonus,
                reason=_REFUND_REASON, idempotency_key=f"{key}:refund:bonus",
                meta={"journal_export_claim": row.claim_id},
            )
        if row.reserved_main > _ZERO:
            await bank.credit_user_from_bank_nocommit(
                db, global_id=row.global_id, amount=row.reserved_main,
                reason=_REFUND_REASON, idempotency_key=f"{key}:refund:main",
                meta={"journal_export_claim": row.claim_id},
            )
        await _mark_hold(db, row, "rejected")
    row.state = "rejected"


async def _lock_checkpoint(db, global_id: int, now: datetime) -> UserJournalExportCheckpoint:
    stmt = insert(_CHECKPOINT).values(
        global_id=global_id, last_free_at=None, claim_id=token_hex(16),
        state="rejected", lease_until=now, paid=False,
        reserved_bonus=_ZERO, reserved_main=_ZERO,
    ).on_conflict_do_nothing(index_elements=[_CHECKPOINT.global_id])
    await db.execute(stmt)
    return (await db.execute(
        select(_CHECKPOINT).where(_CHECKPOINT.global_id == global_id).with_for_update()
    )).scalar_one()


async def _recover_owner_expired(global_id: int, now: datetime) -> None:
    async with db_session() as db, db.begin():
        row = (await db.execute(
            select(_CHECKPOINT).where(
                _CHECKPOINT.global_id == global_id,
                _CHECKPOINT.state.in_(("pending", "sending", "uncertain")),
                _CHECKPOINT.lease_until <= now,
            ).with_for_update()
        )).scalar_one_or_none()
        if row is not None:
            await _release(db, row)


async def claim_user_export(
    global_id: int, *, paid_confirmed: bool = False,
    request_key: str | None = None, now: datetime | None = None,
) -> ExportClaim:
    now = now or datetime.now(UTC)
    await _recover_owner_expired(global_id, now)
    async with db_session() as db, db.begin():
        row = await _lock_checkpoint(db, global_id, now)
        if row.state in {"pending", "sending", "uncertain"}:
            if row.lease_until > now:
                raise ExportBusy("JOURNAL_EXPORT_BUSY")
            # A stale, unconfirmed delivery cannot become a paid/final charge.
            await _release(db, row)
        next_free = _next_free(row)
        paid = next_free is not None and next_free > now
        if paid and (not paid_confirmed or not request_key):
            assert next_free is not None
            raise ExportPaymentRequired(next_free)
        claim_id = request_key if paid else token_hex(16)
        if not claim_id:
            raise ValueError("JOURNAL_EXPORT_PAYMENT_KEY_REQUIRED")
        bonus = main = _ZERO
        if paid:
            key = _key(global_id, claim_id)
            if await bank._find_log_by_idk(db, key + ":bonus") or await bank._find_log_by_idk(db, key + ":main"):
                raise ExportBusy("JOURNAL_EXPORT_ALREADY_PROCESSED")
            try:
                await bank.spend_user_to_bank_bonus_then__main__nocommit(
                    db, global_id=global_id, amount=_COST, reason=_HOLD_REASON,
                    idempotency_key=key,
                    meta={"journal_export_claim": claim_id, "journal_export_state": "reserved"},
                )
            except ValueError as exc:
                raise ExportFundsUnavailable("JOURNAL_EXPORT_INSUFFICIENT_FUNDS") from exc
            for name in ("bonus", "main"):
                entry = await bank._find_log_by_idk(db, f"{key}:{name}")
                if entry is not None:
                    if (entry["global_id"] != global_id or entry["reason"] != _HOLD_REASON
                            or entry["direction"] != "debit" or entry["balance_type"] != name
                            or entry["amount"] <= _ZERO):
                        raise RuntimeError("JOURNAL_EXPORT_LEDGER_SCOPE_INVALID")
                    if name == "bonus":
                        bonus = entry["amount"]
                    else:
                        main = entry["amount"]
            if bonus + main != _COST:
                raise RuntimeError("JOURNAL_EXPORT_RESERVE_INVALID")
        row.claim_id = claim_id
        row.state = "pending"
        row.lease_until = now + _LEASE
        row.paid = paid
        row.reserved_bonus = bonus
        row.reserved_main = main
        return ExportClaim(global_id, claim_id, paid)


async def transition_export_claim(claim: ExportClaim, before: str, after: str) -> bool:
    async with db_session() as db, db.begin():
        row = (await db.execute(
            select(_CHECKPOINT).where(
                _CHECKPOINT.global_id == claim.global_id,
                _CHECKPOINT.claim_id == claim.claim_id,
                _CHECKPOINT.state == before,
            ).with_for_update()
        )).scalar_one_or_none()
        if row is None:
            return False
        if after == "sent":
            if row.paid:
                await _mark_hold(db, row, "settled")
            else:
                row.last_free_at = datetime.now(UTC)
        elif after == "rejected":
            await _release(db, row)
        if after in {"sending", "uncertain"}:
            row.lease_until = datetime.now(UTC) + _LEASE
        row.state = after
        return True


async def recover_expired_export_reserves(limit: int = 100) -> int:
    """Bounded recovery of abandoned, unconfirmed reservations."""
    now = datetime.now(UTC)
    async with db_session() as db, db.begin():
        keys = (await db.execute(
            select(_CHECKPOINT.global_id, _CHECKPOINT.claim_id)
            .where(_CHECKPOINT.state.in_(("pending", "sending", "uncertain")), _CHECKPOINT.lease_until <= now)
            .order_by(_CHECKPOINT.lease_until).limit(limit)
        )).all()
    recovered = 0
    for global_id, claim_id in keys:
        async with db_session() as db, db.begin():
            row = (await db.execute(
                select(_CHECKPOINT).where(
                    _CHECKPOINT.global_id == global_id, _CHECKPOINT.claim_id == claim_id,
                    _CHECKPOINT.state.in_(("pending", "sending", "uncertain")),
                    _CHECKPOINT.lease_until <= now,
                ).with_for_update(skip_locked=True)
            )).scalar_one_or_none()
            if row is not None:
                await _release(db, row)
                recovered += 1
    return recovered
