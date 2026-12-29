from __future__ import annotations

from decimal import Decimal

from app.crud.admin import admin_deposit_read_crud as crud
from app.domain.finance.efhc_amounts import exact_efhc_d8
from app.schemas.admin.admin_core_api_schemas import (
    AdminEfhcDepositsRuntimeOut,
    AdminTonInboxItem,
    AdminTonInboxOut,
    AdminUnmatchedIncomingItem,
    AdminUnmatchedIncomingOut,
)
from sqlalchemy.ext.asyncio import AsyncSession


async def read_runtime(db: AsyncSession) -> AdminEfhcDepositsRuntimeOut:
    (
        log_row,
        intent_row,
        status_rows,
        unmatched_count,
        reconcile_value,
        watcher_row,
    ) = await crud.read_runtime(db)
    status_counters = {
        str(row.get("status") or "unknown"): int(row.get("cnt", 0) or 0)
        for row in status_rows
    }
    return AdminEfhcDepositsRuntimeOut(
        ok=True,
        credited_efhc_operations_count=int(
            log_row.get("credited_efhc_operations_count", 0) or 0
        ),
        credited_efhc_total=format(
            exact_efhc_d8(log_row.get("credited_efhc_total") or 0), "f"
        ),
        credited_efhc_30d=format(
            exact_efhc_d8(log_row.get("credited_efhc_30d") or 0), "f"
        ),
        credited_efhc_24h=format(
            exact_efhc_d8(log_row.get("credited_efhc_24h") or 0), "f"
        ),
        pending_manual_count=int(
            log_row.get("pending_manual_count", 0) or 0
        ),
        error_retry_count=int(log_row.get("error_retry_count", 0) or 0),
        error_user_count=int(log_row.get("error_user_count", 0) or 0),
        auto_credited_count=int(
            log_row.get("auto_credited_count", 0) or 0
        ),
        pending_intents_count=int(
            intent_row.get("pending_intents_count", 0) or 0
        ),
        total_count=int(log_row.get("total_count", 0) or 0),
        status_counters=status_counters,
        error_total=int(log_row.get("error_total", 0) or 0),
        retry_waiting_count=int(
            log_row.get("retry_waiting_count", 0) or 0
        ),
        unmatched_count=unmatched_count,
        last_reconcile_success_at=(
            str(reconcile_value)
            if reconcile_value is not None
            else None
        ),
        last_watcher_at=(
            str(watcher_row.get("executed_at")) if watcher_row else None
        ),
        last_watcher_status=(
            str(watcher_row.get("status")) if watcher_row else None
        ),
    )


async def list_inbox(
    db: AsyncSession,
    *,
    status: str | None,
    q: str | None,
    gid: int | None,
    cursor_id: int | None,
    safe_limit: int,
) -> AdminTonInboxOut:
    rows = await crud.read_inbox(
        db,
        status=status,
        q=q,
        gid=gid,
        cursor_id=cursor_id,
        safe_limit=safe_limit,
    )
    has_more = len(rows) > safe_limit
    rows = rows[:safe_limit]
    items = [
        AdminTonInboxItem(
            id=int(row["id"]),
            tx_hash=str(row["tx_hash"]),
            amount=format(exact_efhc_d8(row["credited_efhc"]), "f")
            if row.get("credited_efhc") is not None
            else format(Decimal(str(row["amount"])), "f"),
            asset=row.get("asset"),
            purpose=row.get("purpose"),
            memo=row.get("memo"),
            from_address=row.get("from_address"),
            to_address=row.get("to_address"),
            status=str(row.get("status") or "received"),
            resolved_global_id=(
                f"{int(row['resolved_global_id']):010d}"
                if row.get("resolved_global_id") is not None
                else None
            ),
            parsed_tg_id=(
                int(row["parsed_tg_id"])
                if row.get("parsed_tg_id") is not None
                else None
            ),
            parsed_sku=row.get("parsed_sku"),
            retries_count=int(row.get("retries_count", 0) or 0),
            next_retry_at=row.get("next_retry_at"),
            processed_at=row.get("processed_at"),
            last_error=row.get("last_error"),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
        for row in rows
    ]
    return AdminTonInboxOut(
        ok=True,
        items=items,
        next_cursor_id=(items[-1].id if has_more and items else None),
    )


async def list_unmatched(
    db: AsyncSession,
    *,
    q: str | None,
    gid: int | None,
    cursor_id: int | None,
    safe_limit: int,
) -> AdminUnmatchedIncomingOut:
    rows = await crud.read_unmatched(
        db, q=q, gid=gid, cursor_id=cursor_id, safe_limit=safe_limit
    )
    has_more = len(rows) > safe_limit
    rows = rows[:safe_limit]
    items = [
        AdminUnmatchedIncomingItem(
            id=int(row["id"]),
            tx_hash=str(row["tx_hash"]),
            asset=str(row.get("asset") or "TON"),
            amount=str(row.get("amount_asset_d8") or "0"),
            from_address=row.get("from_address"),
            to_address=row.get("to_address"),
            memo=row.get("memo"),
            reason=row.get("reason"),
            resolved_global_id=(
                f"{int(row['resolved_global_id']):010d}"
                if row.get("resolved_global_id") is not None
                else None
            ),
            created_at=row["created_at"],
        )
        for row in rows
    ]
    return AdminUnmatchedIncomingOut(
        ok=True,
        items=items,
        next_cursor_id=(items[-1].id if has_more and items else None),
    )
