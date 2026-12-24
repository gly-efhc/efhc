from __future__ import annotations

from typing import Any
from app.core.logging_core import get_logger
from app.schemas.admin.admin_withdrawal_api_schemas import RejectIn
from app.services.admin.admin_logging import AdminLogger
from app.services.admin.admin_rbac import AdminUser
from app.services.admin.admin_withdrawals_service import WithdrawalApproveRequest, WithdrawalPayoutReserveRequest, WithdrawalsService
from app.services.common_errors import EfhcConflictError
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)


class WithdrawOperationError(Exception):
    def __init__(self, *, status_code: int, detail: Any):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


def _withdraw_paid_request(
    raw: dict[str, Any] | None,
    *,
    idempotency_key: str,
    evidence_request: bool = False,
) -> WithdrawalApproveRequest:
    data = raw or {}
    return WithdrawalApproveRequest(
        tx_hash=data.get("tx_hash"),
        payout_ref=data.get("payout_ref"),
        external_message_boc=data.get("external_message_boc") if evidence_request else None,
        wallet_send_confirmed=bool(
            data.get("wallet_send_confirmed", False)
        ),
        wallet_provider=data.get("wallet_provider"),
        sender_wallet_address=data.get("sender_wallet_address"),
        confirmation_mode=data.get("confirmation_mode"),
        reason=data.get("reason"),
        comment_override=data.get("comment_override"),
        comment_auto_translated=bool(
            data.get("comment_auto_translated", False)
        ),
        idempotency_key=str(idempotency_key),
    )


async def admin_payout_reserve_operation(db: AsyncSession, *, request_id: int, admin: AdminUser, payload: WithdrawalPayoutReserveRequest, idempotency_key: str) -> dict:
    try:
        out = await WithdrawalsService.reserve_payout_attempt(
            db,
            withdrawal_id=int(request_id),
            req=payload,
            idempotency_key=str(idempotency_key),
            admin=admin,
        )
        return {"ok": True, "result": out}
    except EfhcConflictError as exc:
        await db.rollback()
        raise WithdrawOperationError(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        await db.rollback()
        raise WithdrawOperationError(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        await db.rollback()
        logger.exception("withdraw payout reserve failed")
        raise WithdrawOperationError(
            status_code=500, detail="WITHDRAW_PAYOUT_RESERVE_UNAVAILABLE"
        ) from exc


async def admin_payout_reservation_operation(db: AsyncSession, *, request_id: int, admin: AdminUser) -> dict:
    try:
        out = await WithdrawalsService.get_payout_reservation(
            db, withdrawal_id=int(request_id), admin=admin
        )
        return {"ok": True, "result": out}
    except EfhcConflictError as exc:
        await db.rollback()
        raise WithdrawOperationError(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        await db.rollback()
        raise WithdrawOperationError(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        await db.rollback()
        logger.exception("withdraw payout reservation read failed")
        raise WithdrawOperationError(
            status_code=500, detail="WITHDRAW_PAYOUT_RESERVATION_UNAVAILABLE"
        ) from exc


async def admin_payout_evidence_operation(db: AsyncSession, *, request_id: int, admin: AdminUser, payload: dict | None, idempotency_key: str) -> dict:
    try:
        req = _withdraw_paid_request(
            payload, idempotency_key=str(idempotency_key), evidence_request=True
        )
        out = await WithdrawalsService.record_payout_evidence(
            db, withdrawal_id=int(request_id), req=req, admin=admin
        )
        return {"ok": True, "result": out}
    except EfhcConflictError as exc:
        await db.rollback()
        raise WithdrawOperationError(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        await db.rollback()
        # Do not log a Pydantic input error: it may contain a signed BOC.
        raise WithdrawOperationError(status_code=400, detail="WITHDRAW_PAYOUT_EVIDENCE_INVALID") from exc
    except Exception as exc:
        await db.rollback()
        logger.error("withdraw payout evidence failed (%s)", type(exc).__name__)
        raise WithdrawOperationError(
            status_code=500, detail="WITHDRAW_PAYOUT_EVIDENCE_UNAVAILABLE"
        ) from exc


async def admin_mark_paid_operation(db: AsyncSession, *, request_id: int, admin: AdminUser, payload: dict | None, idempotency_key: str) -> dict:
    try:
        req = _withdraw_paid_request(
            payload, idempotency_key=str(idempotency_key)
        )
        out = await WithdrawalsService.mark_withdrawal_paid(
            db, withdrawal_id=int(request_id), req=req, admin=admin
        )
        return {"ok": True, "result": out}
    except EfhcConflictError as exc:
        await db.rollback()
        raise WithdrawOperationError(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        await db.rollback()
        logger.exception("withdraw mark-paid failed")
        raise WithdrawOperationError(
            status_code=500, detail="WITHDRAW_MARK_PAID_UNAVAILABLE"
        ) from exc


async def admin_approve_operation(db: AsyncSession, *, request_id: int, admin: AdminUser, payload: dict | None, idempotency_key: str) -> dict:
    try:
        req = _withdraw_paid_request(
            payload, idempotency_key=str(idempotency_key)
        )
        out = await WithdrawalsService.approve_withdrawal(
            db,
            withdrawal_id=int(request_id),
            req=req,
            admin=admin,
        )
        return {"ok": True, "result": out}
    except EfhcConflictError as exc:
        await db.rollback()
        raise WithdrawOperationError(
            status_code=409,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        await db.rollback()
        try:
            await AdminLogger.write(
                db,
                actor_global_id=admin.global_id,
                admin_id=admin.id,
                action="WITHDRAW_APPROVE_ATTEMPT_FAIL",
                entity="withdraw_request",
                entity_id=int(request_id),
                details=str(exc),
            )
            await db.commit()
        except Exception:
            await db.rollback()
        logger.exception("withdraw approve failed")
        raise WithdrawOperationError(
            status_code=500,
            detail="WITHDRAW_APPROVE_UNAVAILABLE",
        ) from exc


async def admin_reject_operation(db: AsyncSession, *, request_id: int, admin: AdminUser, payload: RejectIn, idempotency_key: str) -> dict:
    try:
        out = await WithdrawalsService.reject_withdrawal(
            db,
            withdrawal_id=int(request_id),
            reason=str(payload.reason),
            idempotency_key=str(idempotency_key),
            admin=admin,
            comment_override=payload.comment_override,
            comment_auto_translated=bool(
                payload.comment_auto_translated
            ),
        )
        return {"ok": True, "result": out}
    except EfhcConflictError as exc:
        await db.rollback()
        raise WithdrawOperationError(
            status_code=409,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        await db.rollback()
        try:
            await AdminLogger.write(
                db,
                actor_global_id=admin.global_id,
                admin_id=admin.id,
                action="WITHDRAW_REJECT_ATTEMPT_FAIL",
                entity="withdraw_request",
                entity_id=int(request_id),
                details=str(exc),
            )
            await db.commit()
        except Exception:
            await db.rollback()
        logger.exception("withdraw reject failed")
        raise WithdrawOperationError(
            status_code=500,
            detail="WITHDRAW_REJECT_UNAVAILABLE",
        ) from exc
