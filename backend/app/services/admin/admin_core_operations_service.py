from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.core.logging_core import get_logger
from app.crud.admin import admin_core_read_crud as crud
from app.deps import AuthContext, d8
from app.identity.types import global_id_from_database
from app.schemas.admin.admin_core_api_schemas import (
    AdminEfhcDepositIn,
    AdminEfhcDepositOut,
    AdminTransferIn,
    AdminTransferOut,
    ReportsOverviewOut,
)
from app.services.admin.admin_bank_service import (
    BankService,
    BankUserTransferRequest,
)
from app.services.admin.admin_logging import AdminLogger
from app.services.admin.admin_rbac import RBAC
from app.services.bank_metrics_snapshot_service import (
    refresh_bank_metrics_snapshot,
    snapshot_to_facts,
)
from app.services.efhc_deposits_service import (
    DepositError,
    process_efhc_deposit,
)
from app.services.transactions_service import (
    IdempotencyPayloadConflictError,
)
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)


class AdminCoreOperationError(Exception):
    def __init__(self, *, status_code: int, detail: Any):
        super().__init__(str(detail))
        self.status_code = status_code
        self.detail = detail


async def transfer(
    db: AsyncSession,
    *,
    payload: AdminTransferIn,
    auth: AuthContext,
    idempotency_key: str,
) -> AdminTransferOut:
    if payload.amount is None or Decimal(payload.amount) <= Decimal(
        "0"
    ):
        raise AdminCoreOperationError(
            status_code=400,
            detail="Сумма должна быть больше нуля.",
        )

    global_id = int(payload.global_id.value)
    amount_q8 = d8(payload.amount)

    try:
        admin = RBAC.admin_from_auth_context(auth)
        req = BankUserTransferRequest.model_validate(
            {
                "global_id": global_id_from_database(global_id),
                "amount": amount_q8,
                "direction": payload.direction,
                "balance_type": "REGULAR"
                if payload.balance == "main"
                else "BONUS",
                "reason": payload.reason
                or "Ручная корректировка администратора",
                "idempotency_key": idempotency_key,
            }
        )
        transfer_result = await BankService.manual_bank_user_transfer(
            db,
            req=req,
            admin=admin,
        )
    except IdempotencyPayloadConflictError as exc:
        raise AdminCoreOperationError(
            status_code=409,
            detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
        ) from exc
    except (HTTPException, AdminCoreOperationError):
        raise
    except Exception as exc:
        logger.exception("admin_transfer failed: %s", exc)
        raise AdminCoreOperationError(
            status_code=500,
            detail="Не удалось выполнить корректировку.",
        ) from exc

    try:
        owner_row = await crud.read_transfer_owner(
            db, global_id=global_id
        )
        if owner_row:
            resolved_global_id = int(owner_row[0])
            mb, bb = owner_row[1], owner_row[2]
        else:
            resolved_global_id = global_id
            mb, bb = Decimal("0"), Decimal("0")
    except Exception:
        resolved_global_id = global_id
        mb, bb = Decimal("0"), Decimal("0")

    bank_balance = await BankService.get_bank_balance(db)

    return AdminTransferOut(
        ok=True,
        global_id=f"{int(resolved_global_id):010d}",
        balance=payload.balance,
        direction=payload.direction,
        amount=str(d8(payload.amount)),
        bank_balance_after=str(bank_balance.balance),
        user__main__after=str(d8(mb)),
        user_bonus_after=str(d8(bb)),
        idempotency_key=idempotency_key,
        reused=bool(transfer_result.get("reused", False)),
    )


async def process_deposit(
    db: AsyncSession, *, payload: AdminEfhcDepositIn, auth: AuthContext
) -> AdminEfhcDepositOut:
    admin = RBAC.admin_from_auth_context(auth)
    try:
        result = await process_efhc_deposit(
            db=db,
            tx_hash=payload.tx_hash,
        )
        result_global_id = result.get("global_id")
        await AdminLogger.write(
            db,
            actor_global_id=admin.global_id,
            admin_id=admin.id,
            action="EFHC_DEPOSIT_EMERGENCY_PROCESS",
            entity="ton_inbox",
            entity_id=None,
            details=(
                f"tx_hash = {payload.tx_hash}; "
                f"ok = {bool(result.get('ok', False))}; "
                f"result = {result.get('error') or 'processed'}"
            ),
            required=True,
        )
        await db.commit()

        error = result.get("error")
        if error == "materialized_tx_not_found":
            raise AdminCoreOperationError(status_code=404, detail=error)
        if error == "settlement_already_claimed":
            raise AdminCoreOperationError(status_code=409, detail=error)

        return AdminEfhcDepositOut(
            ok=bool(result.get("ok", False)),
            detail=result.get("detail"),
            error=error,
            tx_hash=str(result.get("tx_hash", payload.tx_hash)),
            amount=str(result.get("amount", "0")),
            global_id=(
                str(result_global_id)
                if result_global_id is not None
                else None
            ),
            main_balance_after=result.get("new__main__balance"),
            bonus_balance_after=result.get("new_bonus_balance"),
        )
    except (HTTPException, AdminCoreOperationError):
        raise
    except DepositError as exc:
        await db.rollback()
        try:
            await AdminLogger.write(
                db,
                actor_global_id=admin.global_id,
                admin_id=admin.id,
                action="EFHC_DEPOSIT_EMERGENCY_REJECTED",
                entity="ton_inbox",
                entity_id=None,
                details=(
                    f"tx_hash = {payload.tx_hash}; "
                    f"error = {type(exc).__name__}"
                ),
                required=True,
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise
        raise AdminCoreOperationError(
            status_code=400,
            detail=(
                'Подтверждённую входящую операцию обработать нельзя.'
            ),
        ) from exc
    except Exception as exc:
        await db.rollback()
        logger.exception("admin_process_efhc_deposit failed: %s", exc)
        raise AdminCoreOperationError(
            status_code=500,
            detail="Не удалось обработать внешний депозит EFHC.",
        ) from exc


async def read_overview(db: AsyncSession) -> ReportsOverviewOut:
    counters: dict[str, int] = {
        "ton_inbox_total": 0,
        "ton_inbox_errors": 0,
        "efhc_transfers_total": 0,
        "efhc_transfers_deficit": 0,
        "users_total": 0,
        "users_active": 0,
        "users_inactive": 0,
    }
    facts: dict[str, str] = {
        "panels_total_bought": "0",
        "panels_total_active": "0",
        "panels_total_archived": "0",
        "panels_total_paid_efhc": "0.00000000",
        "panels_total_paid__main__efhc": "0.00000000",
        "panels_total_paid_bonus_efhc": "0.00000000",
        "users_total_generated_kwh": "0.00000000",
        "users_total_exchanged_kwh": "0.00000000",
        "users_total__main__efhc": "0.00000000",
        "users_total_bonus_efhc": "0.00000000",
        "users_total_efhc": "0.00000000",
        "referrals_total_bonus_paid_efhc": "0.00000000",
        "withdraw_bonus_total_efhc": "0.00000000",
        "bank_total_efhc": "0.00000000",
        "bank_users_balance_diff_efhc": "0.00000000",
        "bank_users_balance_match": "OK",
        "bank_metrics_ready": "0",
    }
    notes: str | None = None

    try:
        # work pass audit repair: keep this admin report as a
        # bounded read-only snapshot. One SQL round-trip is easier
        # to reason about than 15+ sequential raw queries.
        row = await crud.read_overview(db)
        if row:
            counters["ton_inbox_total"] = int(
                row["ton_inbox_total"] or 0
            )
            counters["ton_inbox_errors"] = int(
                row["ton_inbox_errors"] or 0
            )
            counters["efhc_transfers_total"] = int(
                row["efhc_transfers_total"] or 0
            )
            counters["efhc_transfers_deficit"] = int(
                row["efhc_transfers_deficit"] or 0
            )
            counters["users_total"] = int(row["total_users"] or 0)
            counters["users_active"] = int(row["active_users"] or 0)
            counters["users_inactive"] = int(row["inactive_users"] or 0)
            # OWNER: expose only confirmed queue counts in the existing
            # snapshot.
            if row.get("withdrawals_waiting") is not None:
                counters["withdrawals_waiting"] = int(
                    row["withdrawals_waiting"]
                )
            if row.get("vip_nft_waiting") is not None:
                counters["vip_nft_waiting"] = int(
                    row["vip_nft_waiting"]
                )

            facts["panels_total_bought"] = str(
                int(row["panels_total_bought"] or 0)
            )
            facts["panels_total_active"] = str(
                int(row["panels_total_active"] or 0)
            )
            facts["panels_total_archived"] = str(
                int(row["panels_total_archived"] or 0)
            )
            facts["panels_total_paid_efhc"] = str(
                d8(row["total_paid"] or 0)
            )
            facts["panels_total_paid__main__efhc"] = str(
                d8(row["total_paid_main"] or 0)
            )
            facts["panels_total_paid_bonus_efhc"] = str(
                d8(row["total_paid_bonus"] or 0)
            )
            facts["users_total_generated_kwh"] = str(
                d8(row["total_generated"] or 0)
            )
            facts["users_total_exchanged_kwh"] = str(
                d8(row["total_exchanged"] or 0)
            )
            facts["users_total__main__efhc"] = str(
                d8(row["total_main"] or 0)
            )
            facts["users_total_bonus_efhc"] = str(
                d8(row["total_bonus"] or 0)
            )
            users_total = d8(
                (row["total_main"] or 0) + (row["total_bonus"] or 0)
            )
            facts["users_total_efhc"] = str(users_total)
            bank_total = d8(row["bank_total"] or 0)
            facts["bank_total_efhc"] = str(bank_total)
            facts["referrals_total_bonus_paid_efhc"] = str(
                d8(row["total_ref_bonus"] or 0)
            )
            facts["withdraw_bonus_total_efhc"] = str(
                d8(row["total_withdraw_bonus"] or 0)
            )
            diff_val = d8(bank_total - users_total)
            facts["bank_users_balance_diff_efhc"] = str(diff_val)
            facts["bank_users_balance_match"] = (
                "OK" if diff_val == d8(0) else "BUG"
            )

    except Exception as exc:
        await db.rollback()
        logger.warning("reports_overview partial: %s", exc)
        notes = (
            "Таблицы ещё не инициализированы или "
            "миграции не применены. "
            "Проверьте alembic."
        )

    try:
        bank_metrics_snapshot = await refresh_bank_metrics_snapshot(db)
        facts.update(snapshot_to_facts(bank_metrics_snapshot))
        await db.commit()
    except Exception as exc:
        await db.rollback()
        logger.warning(
            "reports_overview bank metrics snapshot partial: %s", exc
        )
        suffix = (
            "bank_metrics_snapshot не обновлён; примените "
            "URGENT_BANK_METRICS_SNAPSHOT.sql для существующей базы."
        )
        notes = f"{notes} {suffix}".strip() if notes else suffix

    return ReportsOverviewOut(
        ok=True,
        ts=datetime.now(UTC),
        counters=counters,
        facts=facts,
        notes=notes,
    )
