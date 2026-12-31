# backend/app/routes/admin_routes.py
# ======================================================================
# Назначение:
# Админ-API EFHC Bot: корректировки балансов «банк↔пользователь»,
# ручная реконсиляция входящих TON, сводные отчёты, тех.диагностика.
#
# Канон:
# - Любые денежные операции идут только через transactions_service.
# - Денежные POST требуют Idempotency-Key (строгая идемпотентность).
# - Пользователи не могут уходить в минус (правило сервисов/БД).
# - Банк может быть в минусе (фиксируется в логах).
# - Доступ: require_admin.
#
# Запреты:
# - Никаких прямых SQL для денег из роутов; только сервисные функции.
# - Никаких P2P user→user; корректировки только «пользователь↔банк».
# ======================================================================

from __future__ import annotations

from typing import Annotated, Any, cast

from app.core.logging_core import get_logger
from app.deps import (
    AuthContext,
    get_db,
    require_admin,
    require_admin_write,
    require_idempotency_key_header_only,
)
from app.identity.types import global_id_from_database
from app.schemas.admin.admin_core_api_schemas import (
    AdminAccessOut,
    AdminEfhcDepositIn,
    AdminEfhcDepositOut,
    AdminEfhcDepositReplayOut,
    AdminEfhcDepositsRuntimeOut,
    AdminTonInboxOut,
    AdminTransferIn,
    AdminTransferOut,
    AdminUnmatchedIncomingOut,
    ReportsOverviewOut,
    TonReconcileIn,
    TonReconcileOut,
)
from app.schemas.admin.admin_daily_report_schemas import (
    DailyReportControlIn,
    DailyReportControlOut,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.services.admin import (
    admin_core_operations_service as core_operations,
)
from app.services.admin import (
    admin_deposit_read_service as deposit_read_service,
)
from app.services.admin.admin_bank_service import (
    BankService,
    MintBurnRequest,
)
from app.services.admin.admin_rbac import RBAC
from app.services.daily_report_control import (
    configure_control,
    read_control,
)
from app.services.reconcile_diagnostics_service import (
    summarize_reconcile_diagnostics,
)
from app.services.transactions_service import (
    IdempotencyPayloadConflictError,
)
from app.services.watcher_service import (
    process_incoming_payments,
    reconcile_last_hours,
    reprocess_single_tx,
    watcher_retry_error,
)
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/access", response_model=AdminAccessOut)
async def admin_access(
    auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminAccessOut:
    (
        'Вернуть доступ после проверки Admin list или подтверждённого '
        'Admin NFT.'
    )

    via_nft = str(getattr(auth, "auth_source", "")) == "admin_nft_id"
    return AdminAccessOut(
        global_id=global_id_from_database(int(auth.global_id)),
        role=str(auth.role),
        access_method="admin_nft" if via_nft else "assigned_admin",
        access_method_label=(
            "Доступ подтверждён Admin NFT"
            if via_nft
            else "Доступ назначен системой"
        ),
    )


@router.get(
    "/daily-report-delivery",
    response_model=DailyReportControlOut,
)
async def admin_daily_report_delivery(
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> DailyReportControlOut:
    response.headers["Cache-Control"] = "private, no-store"
    control = await read_control(db)
    return DailyReportControlOut(
        enabled=control.enabled, start_period=control.start_period
    )


@router.put(
    "/daily-report-delivery",
    response_model=DailyReportControlOut,
)
async def admin_update_daily_report_delivery(
    payload: DailyReportControlIn,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[AuthContext, Depends(require_admin_write)],
) -> DailyReportControlOut:
    response.headers["Cache-Control"] = "private, no-store"
    control = await configure_control(
        db,
        enabled=payload.enabled,
        actor_global_id=int(auth.global_id),
        admin_id=int(auth.admin_id),
    )
    await db.commit()
    return DailyReportControlOut(
        enabled=control.enabled, start_period=control.start_period
    )


@router.post(
    "/transfer",
    response_model=AdminTransferOut,
    summary=(
        "Корректировка «банк↔пользователь» "
        "(только через банк, read-through идемпотентность)"
    ),
)
async def admin_transfer(
    payload: AdminTransferIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_idempotency_key_header_only),
    ],
) -> AdminTransferOut:
    try:
        return await core_operations.transfer(
            db,
            payload=payload,
            auth=_auth,
            idempotency_key=idempotency_key,
        )
    except core_operations.AdminCoreOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.post(
    "/bank/transfers/{transfer_log_id}/rollback",
    summary=(
        "Компенсирующий rollback исходной Admin Bank operation "
        "(Idempotency-Key обязателен)"
    ),
)
async def admin_bank_rollback(
    transfer_log_id: ApiLifetimeId,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_idempotency_key_header_only),
    ],
) -> dict[str, Any]:
    """Выполнить не более одного reversal по исходному ledger id."""
    admin = RBAC.admin_from_auth_context(_auth)
    try:
        result = await BankService.rollback_bank_user_tx(
            db,
            transfer_log_id=int(transfer_log_id),
            idempotency_key=idempotency_key,
            admin=admin,
        )
        return cast(dict[str, Any], result)
    except IdempotencyPayloadConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
        ) from exc
    except ValueError as exc:
        marker = str(exc)
        if marker == "ROLLBACK_ORIGINAL_NOT_FOUND":
            raise HTTPException(status_code=404, detail=marker) from exc
        known_conflicts = {
            "ROLLBACK_SOURCE_MUST_BE_USER_SIDE_ADMIN_TRANSFER",
            "ROLLBACK_SOURCE_MUST_BE_ORIGINAL_ADMIN_TRANSFER",
            "ROLLBACK_SOURCE_DIRECTION_INVALID",
            "ROLLBACK_SOURCE_BALANCE_TYPE_INVALID",
            "ROLLBACK_BALANCE_TYPE_CONFLICT",
            "IDEMPOTENCY_REQUIRED",
        }
        detail = (
            marker
            if marker in known_conflicts
            else "BANK_ROLLBACK_REJECTED"
        )
        raise HTTPException(status_code=409, detail=detail) from exc


@router.get(
    "/bank/balance",
    summary="Баланс банка BANK_EFHC (efhc_core.bank_balance)",
)
async def admin_bank_balance(
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> dict[str, Any]:
    bal = await BankService.get_bank_balance(db)
    return {
        "bank_name": "BANK_EFHC",
        "efhc_main": str(bal.balance),
    }


@router.post(
    "/bank/mint",
    summary="Эмиссия EFHC в банк (Idempotency-Key обязателен)",
)
async def admin_bank_mint(
    payload: MintBurnRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_idempotency_key_header_only),
    ],
) -> dict[str, Any]:
    payload.idempotency_key = idempotency_key
    admin = RBAC.admin_from_auth_context(_auth)
    try:
        res = await BankService.mint_efhc(
            db,
            req=payload,
            admin=admin,
        )
    except IdempotencyPayloadConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
        ) from exc
    return {
        "ok": True,
        "bank_balance_after": str(res.get("current_balance")),
        "idempotency_key": idempotency_key,
        "reused": bool(res.get("reused", False)),
    }


@router.post(
    "/bank/burn",
    summary="Сжигание EFHC в банке (Idempotency-Key обязателен)",
)
async def admin_bank_burn(
    payload: MintBurnRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_idempotency_key_header_only),
    ],
) -> dict[str, Any]:
    payload.idempotency_key = idempotency_key
    admin = RBAC.admin_from_auth_context(_auth)
    try:
        res = await BankService.burn_efhc(
            db,
            req=payload,
            admin=admin,
        )
    except IdempotencyPayloadConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
        ) from exc
    return {
        "ok": True,
        "bank_balance_after": str(res.get("current_balance")),
        "idempotency_key": idempotency_key,
        "reused": bool(res.get("reused", False)),
    }


@router.post(
    "/ton/reconcile",
    response_model=TonReconcileOut,
    summary=("Повторная проверка входящих TON за выбранный период"),
)
async def ton_reconcile(
    payload: TonReconcileIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin_write)],
) -> TonReconcileOut:
    if payload.since_utime is None and payload.last_hours is None:
        raise HTTPException(
            status_code=400,
            detail="Укажите since_utime или last_hours.",
        )

    try:
        if payload.since_utime is not None:
            stats = await process_incoming_payments(
                db=db,
                limit=int(payload.limit),
                since_utime=int(payload.since_utime),
            )
        else:
            if payload.last_hours is None:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "last_hours is required when "
                        "since_utime is null."
                    ),
                )
            stats = await reconcile_last_hours(
                db=db,
                hours=int(payload.last_hours),
                limit=int(payload.limit),
            )
    except Exception as exc:
        logger.exception("ton_reconcile failed: %s", exc)
        raise HTTPException(
            status_code=500,
            detail=(
                'Не удалось повторно проверить входящие TON за '
                'выбранный период.'
            ),
        ) from exc

    diagnostics = await summarize_reconcile_diagnostics(
        db,
        hours=int(payload.last_hours or 6),
    )
    # Persist non-success/manual inbox outcomes and diagnostics at this
    # HTTP boundary.
    await db.commit()
    retry_error = watcher_retry_error(stats)
    processed = sum(
        int(value or 0)
        for key, value in stats.items()
        if key != "error_network"
    )
    credited = int(stats.get("credited", 0) or 0) + int(
        stats.get("paid_auto", 0) or 0
    )
    errors = sum(
        int(value or 0)
        for key, value in stats.items()
        if str(key).startswith("error")
    )
    parsed = sum(
        int(stats.get(key, 0) or 0)
        for key in (
            "parsed",
            "parsed_pending_mapping",
            "pending_manual",
            "paid_pending_manual",
        )
    )
    note = (
        
            'Проверено не более '
            f"""{int(payload.limit)}"""
            ' входящих операций за выбранный период. Повторная '
            'проверка безопасна: одна и та же операция не должна '
            'начисляться повторно.'
        
    )
    if stats.get("error_network", 0):
        note = "Не удалось получить входящие операции от TON API."
    elif retry_error is not None:
        note = "Часть операций ожидает повторной обработки."
    return TonReconcileOut(
        ok=retry_error is None,
        processed=processed,
        parsed=parsed,
        credited=credited,
        duplicates=0,
        errors=errors,
        diagnostics=diagnostics,
        note=note,
    )


@router.post(
    "/efhc-deposits/process",
    response_model=AdminEfhcDepositOut,
    summary=(
        'Аварийная обработка уже подтверждённой входящей операции EFHC'
    ),
)
async def admin_process_efhc_deposit(
    payload: AdminEfhcDepositIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin_write)],
) -> AdminEfhcDepositOut:
    try:
        return await core_operations.process_deposit(
            db, payload=payload, auth=_auth
        )
    except core_operations.AdminCoreOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.get(
    "/efhc-deposits/runtime-summary",
    response_model=AdminEfhcDepositsRuntimeOut,
    summary=(
        'Общее состояние автоматической обработки входящих платежей'
    ),
)
async def admin_efhc_deposits_runtime_summary(
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminEfhcDepositsRuntimeOut:
    return await deposit_read_service.read_runtime(db)


def _admin_global_id_filter(value: str | None) -> int | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip()
    if (
        len(normalized) != 10
        or not normalized.isascii()
        or not normalized.isdigit()
        or normalized == "0000000000"
    ):
        raise HTTPException(
            status_code=422,
            detail="ID пользователя должен состоять ровно из 10 цифр.",
        )
    return int(normalized)


@router.get(
    "/efhc-deposits/inbox",
    response_model=AdminTonInboxOut,
    summary=(
        'Список входящих TON-операций для контроля и восстановления'
    ),
)
async def admin_efhc_deposits_inbox(
    status: str | None = None,
    q: str | None = None,
    global_id: str | None = None,
    cursor_id: ApiLifetimeId | None = None,
    limit: int = 50,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminTonInboxOut:
    safe_limit = max(1, min(int(limit), 100))
    gid = _admin_global_id_filter(global_id)
    return await deposit_read_service.list_inbox(
        db,
        status=status,
        q=q,
        gid=gid,
        cursor_id=cursor_id,
        safe_limit=safe_limit,
    )


@router.get(
    "/efhc-deposits/unmatched",
    response_model=AdminUnmatchedIncomingOut,
    summary=(
        'Входящие операции, которые не удалось автоматически '
        'сопоставить'
    ),
)
async def admin_efhc_deposits_unmatched(
    q: str | None = None,
    global_id: str | None = None,
    cursor_id: ApiLifetimeId | None = None,
    limit: int = 50,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> AdminUnmatchedIncomingOut:
    safe_limit = max(1, min(int(limit), 100))
    gid = _admin_global_id_filter(global_id)
    return await deposit_read_service.list_unmatched(
        db, q=q, gid=gid, cursor_id=cursor_id, safe_limit=safe_limit
    )


@router.post(
    "/efhc-deposits/reprocess/{tx_hash}",
    response_model=AdminEfhcDepositReplayOut,
    summary=(
        'Повторная безопасная обработка выбранной входящей операции'
    ),
)
async def admin_reprocess_efhc_deposit_tx(
    tx_hash: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin_write)],
) -> AdminEfhcDepositReplayOut:
    if not str(tx_hash).strip():
        raise HTTPException(
            status_code=422,
            detail="Укажите хэш входящей транзакции.",
        )
    try:
        replay_status = await reprocess_single_tx(
            db,
            str(tx_hash).strip(),
        )
        if replay_status == "not_found":
            raise HTTPException(
                status_code=404,
                detail=(
                    'Такая входящая транзакция не найдена в журнале.'
                ),
            )
        # Persist non-success/manual replay evidence at this HTTP
        # boundary.
        await db.commit()
        return AdminEfhcDepositReplayOut(
            ok=True,
            tx_hash=str(tx_hash).strip(),
            replay_status=str(replay_status),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(
            "admin_reprocess_efhc_deposit_tx failed: %s",
            exc,
        )
        raise HTTPException(
            status_code=500,
            detail="Не удалось повторно обработать выбранную операцию.",
        ) from exc


@router.get(
    "/reports/overview",
    response_model=ReportsOverviewOut,
    summary="Быстрый обзор ключевых счётчиков",
)
async def reports_overview(
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
) -> ReportsOverviewOut:
    return await core_operations.read_overview(db)
