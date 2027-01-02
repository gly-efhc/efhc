(
    'Административный VIP/NFT-контур без ручного назначения VIP.\n\n'
    'VIP определяется только фактическим владением NFT на '
    'подтверждённом TON-кошельке.\nЗаявки на ручную выдачу VIP NFT '
    "остаются ShopOrder(type='NFT') и не\nдублируются отдельной "
    'таблицей или второй заявкой.\n'
)

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.core.ton_provider_credentials import resolve_ton_provider_key
from app.crud.admin import admin_vip_nft_crud as crud
from app.integrations.ton_sdk_transport import open_toncenter_reader
from app.lib.ton_address import (
    TonAddressError,
    canonicalize_ton_address,
)
from app.lib.ton_tx_hash import tx_hash_identity
from app.services import nft_check_service, shop_service
from app.services.admin.admin_logging import AdminLogger
from sqlalchemy.ext.asyncio import AsyncSession


async def check_user_vip_nft_now(
    db: AsyncSession,
    *,
    global_id: int,
    actor_global_id: int,
) -> dict[str, Any]:
    """Принудительно обновить VIP/Admin NFT для одного global_id."""

    wallet = (
        await nft_check_service.NftCheckService.get_wallet_for_user(
            db,
            int(global_id),
        )
    )
    result = await nft_check_service.check_user_vip_once(
        db,
        global_id=int(global_id),
        force_refresh=True,
    )
    if not wallet:
        # Каноническая проверка уже синхронизировала is_vip=False:
        # отсутствие подтверждённого TON-кошелька не оставляет старый
        # VIP.
        await AdminLogger.write(
            db,
            actor_global_id=int(actor_global_id),
            action="vip_nft_recheck",
            entity="user",
            entity_id=int(global_id),
            details="wallet_missing; vip=false; admin_nft=false",
        )
        await db.commit()
        return {
            "ok": True,
            "state": "wallet_missing",
            "global_id": f"{int(global_id):010d}",
            "is_vip": False,
            "has_admin_nft": False,
            "message": "TON-кошелёк не подключён. VIP не активен.",
        }

    if result is None:
        await db.rollback()
        return {
            "ok": False,
            "state": "check_failed",
            "global_id": f"{int(global_id):010d}",
            "is_vip": False,
            "has_admin_nft": False,
            "message": (
                'Не удалось проверить NFT. Повторите проверку позже.'
            ),
        }

    from app.services.admin.admin_rbac import EFHC_SUPERADMIN_GLOBAL_ID

    if int(global_id) == EFHC_SUPERADMIN_GLOBAL_ID:
        try:
            credential = (
                await nft_check_service.refresh_admin_credential(
                    db, force=True
                )
            )
        except nft_check_service.NftCheckError:
            credential = None
        result = result.model_copy(
            update={
                "has_admin_nft": bool(
                    credential and credential.has_admin_nft
                ),
            }
        )
    await AdminLogger.write(
        db,
        actor_global_id=int(actor_global_id),
        action="vip_nft_recheck",
        entity="user",
        entity_id=int(global_id),
        details=(
            f"vip={bool(result.is_vip)}; "
            f"admin_nft={bool(result.has_admin_nft)}"
        ),
    )
    await db.commit()
    return {
        "ok": True,
        "state": "vip_active" if result.is_vip else "vip_inactive",
        "global_id": f"{int(global_id):010d}",
        "is_vip": bool(result.is_vip),
        "has_admin_nft": bool(result.has_admin_nft),
        "checked_at": result.checked_at.isoformat(),
        "message": (
            "VIP NFT найден. Статус обновлён."
            if result.is_vip
            else "VIP NFT не найден. Статус обновлён."
        ),
    }


async def check_all_vip_nft_now(
    db: AsyncSession,
    *,
    actor_global_id: int,
) -> dict[str, Any]:
    """Принудительно проверить всех пользователей с TON-кошельками."""

    result = await nft_check_service.check__all__users_once(
        db,
        force_refresh=True,
    )
    checked = int(result["checked"])
    failed = int(result["failed"])
    changed = int(result["changed"])
    if not failed:
        message = "Проверка VIP и NFT завершена."
    elif checked:
        message = "Проверка VIP и NFT выполнена частично."
    else:
        message = "Не удалось проверить VIP и NFT."
    await AdminLogger.write(
        db,
        actor_global_id=int(actor_global_id),
        action="vip_nft_recheck_all",
        entity="vip_nft",
        entity_id=None,
        details=(
            f"checked={checked}; failed={failed}; changed={changed}"
        ),
    )
    await db.commit()
    return {
        "ok": failed == 0,
        "checked": checked,
        "changed": changed,
        "failed": failed,
        "message": message,
    }


async def list_vip_nft_requests(
    db: AsyncSession,
    *,
    limit: int = 50,
    cursor: str | None = None,
    status: str | None = None,
    global_id: int | None = None,
) -> dict[str, Any]:
    """Вернуть Shop NFT-заказы как единую очередь ручной выдачи."""

    page = await shop_service.admin_list_orders(
        db,
        limit=int(limit),
        cursor=cursor,
        status=status,
        item_type="NFT",
        global_id=global_id,
        nft_issuance_view=True,
    )
    counts_result = await crud.count_nft_orders_by_status(
        db, global_id=global_id
    )
    counts = {
        str(row.status): int(row.cnt or 0)
        for row in counts_result.fetchall()
    }
    return {
        **page,
        "counts": {
            "total": sum(counts.values()),
            "waiting": int(counts.get("PAID_PENDING_MANUAL", 0)),
            "issued": int(counts.get("APPROVED", 0)),
            "rejected": int(counts.get("REJECTED", 0)),
        },
    }


async def _expected_nft_recipient(
    db: AsyncSession | None, *, global_id: int, extra: dict[str, Any],
) -> str:
    raw_wallet = str(
        extra.get("delivery_wallet_address")
        or extra.get("payer_wallet_address")
        or ""
    ).strip()
    if not raw_wallet:
        if db is None:
            raise ValueError("NFT_REQUEST_RECIPIENT_UNAVAILABLE")
        try:
            raw_wallet = await shop_service.verified_vip_delivery_wallet(
                db, global_id=global_id,
            )
        except ValueError as exc:
            raise ValueError("NFT_REQUEST_RECIPIENT_UNAVAILABLE") from exc
    try:
        return canonicalize_ton_address(raw_wallet)
    except TonAddressError as exc:
        raise ValueError("NFT_REQUEST_RECIPIENT_UNAVAILABLE") from exc


async def verify_nft_delivery_recipient(
    db: AsyncSession | None,
    *,
    global_id: int,
    extra: dict[str, Any],
    transaction_id: str | None,
) -> None:
    """Compare the actual NFT recipient to a canonical expected wallet."""
    _, _, tx_hash = tx_hash_identity(transaction_id or "")
    if tx_hash is None:
        raise ValueError("NFT_REQUEST_TRANSACTION_ID_INVALID")
    expected = await _expected_nft_recipient(
        db, global_id=global_id, extra=extra,
    )

    settings = get_settings()
    if settings.TON_NETWORK != "mainnet":
        raise ValueError("NFT_REQUEST_TRANSACTION_UNAVAILABLE")
    try:
        async with open_toncenter_reader(
            network="mainnet",
            api_key=await resolve_ton_provider_key("toncenter"),
            timeout=8.0,
        ) as reader:
            page = await reader.nft_transfer_actions(tx_hash)
    except Exception as exc:
        raise ValueError("NFT_REQUEST_TRANSACTION_UNAVAILABLE") from exc
    recipients: set[str] = set()
    for action in page.get("actions") or []:
        if (
            not isinstance(action, dict)
            or action.get("type")
            not in {"nft_transfer", "nft_purchase"}
            or action.get("success") is not True
        ):
            continue
        details = action.get("details")
        if not isinstance(details, dict):
            continue
        try:
            recipients.add(
                canonicalize_ton_address(details.get("new_owner") or "")
            )
        except TonAddressError:
            continue
    if not recipients:
        raise ValueError("NFT_REQUEST_TRANSACTION_NOT_FOUND")
    if expected not in recipients:
        raise ValueError("NFT_REQUEST_WRONG_RECIPIENT")


def _order_identity(row: Any, expected: str) -> tuple[Any, ...]:
    return (
        int(row["id"]), int(row["global_id"]), str(row["type"]),
        str(row["status"]), str(row.get("tx_hash") or ""), expected,
    )


def _decision_note(reason: str, decision: str) -> str:
    note = str(reason or "").strip()
    if decision == "issued":
        note = re.sub(
            r"(?:^|\s)\[VIP_NUMBER:[0-9]{4}\](?=\s|$)",
            " ", note, flags=re.I,
        ).strip()
    return note


async def _prepare_nft_issued(
    order_id: int, reason: str, delivery_hash: str | None,
) -> tuple[Any, ...] | None:
    # Read canonical facts and close the read session before waiting
    # for a physical provider ticket. No order row lock over HTTP.
    async with db_session() as read_db:
        row = (await crud.read_nft_order(
            read_db, {"order_id": int(order_id)},
        )).mappings().first()
        if (row is None or row["type"] != "NFT"
                or row["status"] != "PAID_PENDING_MANUAL"
                or not await crud.has_nft_order_payment_proof(read_db, order_id)):
            return None
        if not _decision_note(reason, "issued"):
            raise ValueError("NFT_REQUEST_REASON_REQUIRED")
        _, _, parsed = tx_hash_identity(delivery_hash or "")
        if parsed is None:
            raise ValueError("NFT_REQUEST_TRANSACTION_ID_INVALID")
        extra = row.get("extra") or {}
        extra = extra if isinstance(extra, dict) else {}
        gid = int(row["global_id"])
        expected = await _expected_nft_recipient(
            read_db, global_id=gid, extra=extra,
        )
        identity = _order_identity(row, expected)
    await verify_nft_delivery_recipient(
        None, global_id=gid,
        extra={"delivery_wallet_address": expected},
        transaction_id=delivery_hash,
    )
    return identity


async def decide_vip_nft_request(
    db: AsyncSession,
    *,
    order_id: int,
    decision: Literal["issued", "rejected"],
    reason: str,
    actor_global_id: int,
    admin_id: int | None = None,
    admin_role: str | None = None,
    delivery_tx_hash: str | None = None,
) -> dict[str, Any]:
    (
        'Завершить ручную выдачу NFT или отклонить её с обязательной '
        'причиной.'
    )

    delivery_hash = str(delivery_tx_hash or '').strip() or None
    prepared = await _prepare_nft_issued(
        order_id, reason, delivery_hash,
    ) if decision == 'issued' else None
    row = (
        (
            await crud.lock_nft_order(
                db,
                {"order_id": int(order_id)},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise ValueError("NFT_REQUEST_NOT_FOUND")
    if str(row.get("type") or "") != "NFT":
        raise ValueError("NFT_REQUEST_TYPE_REQUIRED")

    current = str(row.get("status") or "")
    target = "APPROVED" if decision == "issued" else "REJECTED"
    if current == target:
        return {
            "ok": True,
            "order_id": int(order_id),
            "status": current,
            "already_decided": True,
        }
    if current != "PAID_PENDING_MANUAL":
        raise ValueError("NFT_REQUEST_NOT_WAITING_FOR_DECISION")
    if not await crud.has_nft_order_payment_proof(db, order_id):
        raise ValueError("NFT_REQUEST_PAYMENT_UNPROVEN")

    note = _decision_note(reason, decision)
    if not note:
        raise ValueError("NFT_REQUEST_REASON_REQUIRED")
    if decision == "rejected" and delivery_hash:
        raise ValueError("NFT_REQUEST_REJECTED_DELIVERY_HASH_FORBIDDEN")

    extra = row.get("extra") or {}
    if not isinstance(extra, dict):
        extra = {}
    if decision == "issued":
        expected = await _expected_nft_recipient(
            db, global_id=int(row["global_id"]), extra=extra,
        )
        if prepared is None or prepared != _order_identity(row, expected):
            raise ValueError("NFT_REQUEST_TRANSACTION_UNAVAILABLE")
    now = datetime.now(UTC).isoformat()
    extra = dict(extra)
    extra["nft_delivery"] = {
        "decision": decision,
        "reason": note,
        "delivery_tx_hash": delivery_hash,
        "decided_by_global_id": f"{int(actor_global_id):010d}",
        "decided_at": now,
    }

    await crud.write_nft_order_decision(
        db,
        {
            "order_id": int(order_id),
            "status": target,
            "extra": json.dumps(extra, ensure_ascii=False),
        },
    )
    await AdminLogger.write(
        db,
        actor_global_id=int(actor_global_id),
        action=(
            "vip_nft_issued"
            if decision == "issued"
            else "vip_nft_rejected"
        ),
        entity="shop_order",
        entity_id=int(order_id),
        admin_id=admin_id,
        details=(
            f"global_id={int(row['global_id']):010d}; "
            f"reason={note}; delivery_tx={delivery_hash or '-'}"
        ),
        meta={"admin_role": str(admin_role or "")},
        required=True,
    )
    await db.commit()
    return {
        "ok": True,
        "order_id": int(order_id),
        "global_id": f"{int(row['global_id']):010d}",
        "status": target,
        "already_decided": False,
        "message": (
            "Выдача VIP NFT подтверждена."
            if decision == "issued"
            else (
                'Заявка отклонена. Оплата не возвращается '
                'автоматически.'
            )
        ),
    }
