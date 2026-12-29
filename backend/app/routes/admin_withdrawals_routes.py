# backend/app/routes/admin_withdrawals_routes.py
# ======================================================================
# EFHC Bot — Admin: withdrawals.
# - Внешняя идентификация: только global_id.
# - Финансовая модерация требует Idempotency-Key.
# - Роуты тонкие, логика в сервисах.
# ======================================================================

from __future__ import annotations

from typing import Annotated, Any

from app.core.logging_core import get_logger
from app.deps import (
    get_db,
    require_admin,
    require_admin_write,
    require_idempotency_key_header_only,
    require_payout_reservation_key,
)
from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.admin.admin_withdrawal_api_schemas import (
    RejectIn,
    WithdrawRepairOut,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.schemas.outcome_schemas import (
    OutcomeCommentSchema,
    OutcomePromoSchema,
    WithdrawOutcomeBundleSchema,
    WithdrawOutcomePreviewSchema,
)
from app.services.admin import (
    admin_withdraw_operations_service as withdraw_operations,
)
from app.services.admin.admin_rbac import AdminUser
from app.services.admin.admin_withdrawals_service import (
    WithdrawalFilters,
    WithdrawalPayoutReserveRequest,
    WithdrawalRecord,
    WithdrawalsService,
)
from app.services.common_errors import EfhcConflictError
from app.services.outcome_service import (
    get_admin_withdraw_outcome_preview,
)
from app.services.withdraw_service import ensure_consistency
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(
    prefix="/admin/withdrawals",
    tags=["admin:withdrawals"],
)
logger = get_logger(__name__)


def _admin_from_context(auth: Any) -> AdminUser:
    """Преобразовать проверенный admin context без повышения роли."""

    return AdminUser(
        id=int(auth.admin_id),
        global_id=int(auth.global_id),
        tg_id=None,
        role=str(auth.role),
        is_active=True,
    )


@router.post("/repair-consistency", response_model=WithdrawRepairOut)
async def admin_repair_consistency(
    scan_minutes: Annotated[int, Query(ge=1, le=1440)] = 240,
    batch_limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[Any, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_idempotency_key_header_only),
    ],
) -> WithdrawRepairOut:
    admin = _admin_from_context(auth)
    try:
        stats = await ensure_consistency(
            db,
            scan_minutes=int(scan_minutes),
            batch_limit=int(batch_limit),
            actor_global_id=admin.global_id,
            admin_id=admin.id,
            operation_idempotency_key=str(idempotency_key),
        )
    except EfhcConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return WithdrawRepairOut(
        ok=True,
        auto_fixed_hold=int(stats.get("auto_fixed_hold", 0) or 0),
        auto_fixed_refund=int(stats.get("auto_fixed_refund", 0) or 0),
    )


@router.get("", response_model=list[WithdrawalRecord])
async def admin_list_withdrawals(
    global_id: Annotated[ApiExternalGlobalId | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    vip_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
    request_id: ApiLifetimeId | None = None,
) -> list[WithdrawalRecord]:
    if request_id is not None and global_id is None:
        raise HTTPException(
            status_code=422, detail="GLOBAL_ID_REQUIRED_FOR_REQUEST"
        )
    filters = WithdrawalFilters.model_validate(
        {
            "global_id": global_id,
            "request_id": request_id,
            "status": status_filter or None,
            "vip_only": bool(vip_only),
            "limit": int(limit),
            "offset": int(offset),
        }
    )
    try:
        rows = await WithdrawalsService.list_withdrawals(
            db,
            filters=filters,
        )
        return list(rows)
    except Exception:
        logger.exception("withdrawals list failed")
        raise HTTPException(
            status_code=500,
            detail="ADMIN_WITHDRAWALS_UNAVAILABLE",
        ) from None


@router.post("/{request_id}/payout-reserve")
async def admin_payout_reserve(
    request_id: ApiLifetimeId,
    payload: WithdrawalPayoutReserveRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[Any, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_idempotency_key_header_only),
    ],
) -> dict:
    (
        'Reserve one server-authoritative payout attempt before wallet '
        'Send.'
    )
    admin = _admin_from_context(auth)
    try:
        return await withdraw_operations.admin_payout_reserve_operation(
            db,
            request_id=request_id,
            admin=admin,
            payload=payload,
            idempotency_key=idempotency_key,
        )
    except withdraw_operations.WithdrawOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.get("/{request_id}/payout-reservation")
async def admin_payout_reservation(
    request_id: ApiLifetimeId,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[Any, Depends(require_admin)],
) -> dict:
    (
        'Recover an existing reservation without granting a new Send '
        'authority.'
    )
    admin = _admin_from_context(auth)
    try:
        return await (
            withdraw_operations
            .admin_payout_reservation_operation
        )(
            db, request_id=request_id, admin=admin
        )
    except withdraw_operations.WithdrawOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.post("/{request_id}/payout-evidence")
async def admin_payout_evidence(
    request_id: ApiLifetimeId,
    payload: dict | None = None,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[Any, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_payout_reservation_key),
    ],
) -> dict:
    (
        'Сохранить успешный wallet-send как evidence; статус остаётся '
        'PENDING.'
    )
    admin = _admin_from_context(auth)
    try:
        return (
            await withdraw_operations.admin_payout_evidence_operation(
                db,
                request_id=request_id,
                admin=admin,
                payload=payload,
                idempotency_key=idempotency_key,
            )
        )
    except withdraw_operations.WithdrawOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.post("/{request_id}/mark-paid")
async def admin_mark_paid(
    request_id: ApiLifetimeId,
    payload: dict | None = None,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[Any, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_idempotency_key_header_only),
    ],
) -> dict:
    (
        'Retired compatibility action; network settlement is '
        'scheduler-only.'
    )
    admin = _admin_from_context(auth)
    try:
        return await withdraw_operations.admin_mark_paid_operation(
            db,
            request_id=request_id,
            admin=admin,
            payload=payload,
            idempotency_key=idempotency_key,
        )
    except withdraw_operations.WithdrawOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.post("/{request_id}/approve")
async def admin_approve(
    request_id: ApiLifetimeId,
    payload: dict | None = None,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[Any, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_idempotency_key_header_only),
    ],
) -> dict:
    (
        'Retired compatibility action; network settlement is '
        'scheduler-only.'
    )
    admin = _admin_from_context(auth)
    try:
        return await withdraw_operations.admin_approve_operation(
            db,
            request_id=request_id,
            admin=admin,
            payload=payload,
            idempotency_key=idempotency_key,
        )
    except withdraw_operations.WithdrawOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.post("/{request_id}/reject")
async def admin_reject(
    request_id: ApiLifetimeId,
    payload: RejectIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    auth: Annotated[Any, Depends(require_admin_write)],
    idempotency_key: Annotated[
        str,
        Depends(require_idempotency_key_header_only),
    ],
) -> dict:
    """Отклонить заявку (рефанд делает сервис)."""
    admin = _admin_from_context(auth)
    try:
        return await withdraw_operations.admin_reject_operation(
            db,
            request_id=request_id,
            admin=admin,
            payload=payload,
            idempotency_key=idempotency_key,
        )
    except withdraw_operations.WithdrawOperationError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.get(
    "/{request_id}/outcome-preview",
    response_model=WithdrawOutcomePreviewSchema,
)
async def admin_withdraw_outcome_preview(
    request_id: ApiLifetimeId,
    mode: Annotated[str, Query()] = "auto",
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> WithdrawOutcomePreviewSchema:
    preview = await get_admin_withdraw_outcome_preview(
        db,
        request_id=int(request_id),
        mode=str(mode or "auto"),
    )
    bundle = preview.bundle
    promo = bundle.promo
    return WithdrawOutcomePreviewSchema(
        request_id=int(preview.request_id),
        withdrawal_status=str(preview.withdrawal_status),
        preview_mode=str(preview.preview_mode),
        bundle=WithdrawOutcomeBundleSchema(
            request_id=int(bundle.request_id),
            global_id=f"{int(bundle.global_id):010d}",
            outcome_kind=str(bundle.outcome_kind),
            locale=str(bundle.locale),
            comment=OutcomeCommentSchema(
                text=str(bundle.comment.text),
                template_key=bundle.comment.template_key,
                source=str(bundle.comment.source),
                locale=str(bundle.comment.locale),
                manual_override_used=bool(
                    bundle.comment.manual_override_used
                ),
                auto_translated=bool(bundle.comment.auto_translated),
            ),
            promo=(
                OutcomePromoSchema(
                    enabled=bool(promo.enabled),
                    key=promo.key,
                    title=promo.title,
                    body=promo.body,
                    cta_label=promo.cta_label,
                    cta_url=promo.cta_url,
                    source=promo.source,
                )
                if promo is not None
                else None
            ),
            top_zone_enabled=bool(bundle.top_zone_enabled),
            metadata=dict(bundle.metadata or {}),
        ),
    )


__all__ = ["router"]
