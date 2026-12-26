# backend/app/scheduler/withdrawals_processor.py
# ======================================================================
# Назначение кода:
# Обслуживание очереди заявок на вывод.
#
# Канон:
# • Выводы в EFHC требуют админ-подтверждения.
# • Автоматическая часть в планировщике — это контроль/уведомления:
# - сколько pending,
# - есть ли заявки, которые «залипли» слишком долго.
#
# Реальная отправка средств (TON/... на кошелёк пользователя) здесь НЕ
# выполняется.
# ======================================================================

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import timedelta
from time import monotonic

from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.core.scheduler_config import SchedulerSettings
from app.integrations.ton_sdk_payout_receipt import PayoutReadBudget
from app.crud import scheduler_maintenance_crud as progress_crud
from app.crud.admin import admin_withdrawals_crud as payout_crud
from app.services.admin.admin_withdrawals_service import SCHEMA_ADMIN, SCHEMA_CORE, WithdrawalsService, _parse_payout_reservation_ref
from app.lib.time import utcnow
from app.services.scheduler_maintenance_service import read_pending_withdrawals
from app.services.admin.admin_notifications import AdminNotifier

logger = get_logger("efhc.scheduler.withdrawals")


def _utcnow():
    """UTC now для задач планировщика."""
    return utcnow()


async def run_once() -> dict[str, int]:
    """Один проход: метрики очереди и уведомление админа."""
    async with db_session() as db:
        pending = await read_pending_withdrawals(db)

        pending_count = len(pending)
        stale_cutoff = _utcnow() - timedelta(days=3)
        stale_count = sum(
            1
            for r in pending
            if (r.created_at or _utcnow()) < stale_cutoff
        )

        # Логи — всегда.
        logger.info(
            "withdrawals: pending=%s stale=%s",
            pending_count,
            stale_count,
        )

        # Telegram админу — если есть stale.
        if stale_count > 0:
            threshold_days = 3
            message = (
                f"Pending withdrawals: {pending_count}\n"
                f"Stale (>{threshold_days}d): {stale_count}"
            )
            payload_json = json.dumps(
                {
                    "pending_count": int(pending_count),
                    "stale_count": int(stale_count),
                    "threshold_days": int(threshold_days),
                    "source": "withdrawals_processor",
                },
                ensure_ascii=False,
            )
            try:
                notification_id = await AdminNotifier.notify_generic(
                    db,
                    event="withdrawals.stale",
                    message=message,
                    payload_json=payload_json,
                    send_telegram=True,
                )
                logger.info(
                    "withdrawals: stale notification id=%s",
                    notification_id,
                )
            except Exception:
                logger.exception(
                    "withdrawals: stale notification failed"
                )

        return {
            "pending": pending_count,
            "stale": stale_count,
        }


_DISPATCH_KEY = "payout.chain.dispatch"
_LOCK = hashlib.sha256(_DISPATCH_KEY.encode("ascii")).digest()
_LOCK_KEYS = (int.from_bytes(_LOCK[:4], "big", signed=True),
              int.from_bytes(_LOCK[4:8], "big", signed=True))


async def run_network_reconciliation_once() -> dict[str, int]:
    """Existing scheduler task only: bounded positive settlement, no wallet Send."""
    # Keep the transaction-scoped scheduling guard in a separate session:
    # each work transaction is free to checkpoint or settle independently.
    async with db_session() as guard:
        if not (await progress_crud.try_ton_advisory_lock(guard, *_LOCK_KEYS)).scalar_one():
            return {"checked": 0, "settled": 0}
        async with db_session() as db:
            raw = (await progress_crud.read_ton_provider_progress(db, _DISPATCH_KEY)).scalar_one_or_none()
            after = int(raw or "0")
            if after < 0:
                raise ValueError("invalid payout dispatch cursor")
            async def eligible(cursor):
                return (await payout_crud.list_pending_payout_claims(db,
                    {"after_id": cursor, "limit": 6}, SCHEMA_CORE=SCHEMA_CORE,
                    SCHEMA_ADMIN=SCHEMA_ADMIN)).fetchall()
            rows = await eligible(after)
            if not rows and after:
                rows = await eligible(0)
            claims = [(int(row.id), str(row.payout_ref)) for row in rows]
            await db.rollback()
            checked = settled = 0
            deadline = min(180.0, float(SchedulerSettings().TASK_TIMEOUT_SEC) * 0.75)
            budget = PayoutReadBudget(monotonic(), deadline_sec=deadline)
            for claim_id, claim_ref in claims:
                remaining = deadline - budget.elapsed
                if not budget.admission_open or remaining <= 22:
                    break
                per_claim_timeout = min(60.0, remaining)
                claim_budget = budget.for_claim(per_claim_timeout)
                try:
                    reservation = _parse_payout_reservation_ref(claim_ref)
                    if reservation is not None:
                        result = await asyncio.wait_for(WithdrawalsService.reconcile_payout(
                            db, withdrawal_id=claim_id, budget=claim_budget), timeout=per_claim_timeout)
                        settled += int(result.get("status") == "PAID")
                except Exception as exc:
                    await db.rollback()
                    logger.warning("withdrawal network reconciliation deferred (%s)", type(exc).__name__)
                await db.rollback()
                # Dispatch fairness only, never a statement of chain coverage.
                if not await progress_crud.compare_set_ton_provider_progress(
                        db, _DISPATCH_KEY, raw, str(claim_id)):
                    await db.rollback()
                    break
                await db.commit()
                raw = str(claim_id)
                checked += 1
            return {"checked": checked, "settled": settled}


__all__ = ["run_once", "run_network_reconciliation_once"]
