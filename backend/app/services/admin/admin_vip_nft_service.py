"""Административный VIP/NFT-контур без ручного назначения VIP.

VIP определяется только фактическим владением NFT на подтверждённом TON-кошельке.
Заявки на ручную выдачу VIP NFT остаются ShopOrder(type='NFT') и не
дублируются отдельной таблицей или второй заявкой.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Literal

from app.services import nft_check_service, shop_service
from app.services.admin.admin_logging import AdminLogger
from app.crud.admin import admin_vip_nft_crud as crud
from sqlalchemy.ext.asyncio import AsyncSession


ISSUED_STATUSES = frozenset({"APPROVED", "FULFILLED"})
LEGACY_ISSUED_NUMBER = re.compile(r"(?:^|\s)\[VIP_NUMBER:([0-9]{4})\](?=\s|$)", re.I)


class IssuedNftNumberError(ValueError):
    """A correction cannot be applied to the current issuance record."""


def _issued_number(delivery: dict[str, Any]) -> tuple[str, int] | None:
    if delivery.get("decision") != "issued":
        return None
    if "issued_number" in delivery:
        number = delivery["issued_number"]
        revision = delivery.get("number_revision")
        if (
            isinstance(number, str)
            and re.fullmatch(r"[0-9]{4}", number)
            and number != "0000"
            and type(revision) is int
            and revision > 0
        ):
            return number, revision
        return None
    numbers = LEGACY_ISSUED_NUMBER.findall(str(delivery.get("reason") or ""))
    if len(numbers) == 1 and numbers[0] != "0000":
        return numbers[0], 0
    return None


async def check_user_vip_nft_now(
    db: AsyncSession,
    *,
    global_id: int,
    actor_global_id: int,
) -> dict[str, Any]:
    """Принудительно обновить VIP/Admin NFT для одного global_id."""

    wallet = await nft_check_service.NftCheckService.get_wallet_for_user(
        db,
        int(global_id),
    )
    result = await nft_check_service.check_user_vip_once(
        db,
        global_id=int(global_id),
        force_refresh=True,
    )
    if not wallet:
        # Каноническая проверка уже синхронизировала is_vip=False:
        # отсутствие подтверждённого TON-кошелька не оставляет старый VIP.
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
            "message": "Не удалось проверить NFT. Повторите проверку позже.",
        }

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
    )
    counts_result = await crud.count_nft_orders_by_status(db, global_id=global_id)
    counts = {
        str(row.status): int(row.cnt or 0)
        for row in counts_result.fetchall()
    }
    for item in page["items"]:
        delivery = item.get("nft_delivery")
        if item["status"] in ISSUED_STATUSES and isinstance(delivery, dict):
            issued = _issued_number(delivery)
            if issued is not None:
                item["nft_number"], item["issued_number_revision"] = issued
    return {
        **page,
        "counts": {
            "total": sum(counts.values()),
            "waiting": int(counts.get("PAID_PENDING_MANUAL", 0)),
            "issued": int(counts.get("APPROVED", 0)),
            "rejected": int(counts.get("REJECTED", 0)),
        },
    }


async def correct_issued_nft_number(
    db: AsyncSession,
    *,
    order_id: int,
    number: str,
    reason: str,
    expected_revision: int,
    idempotency_key: str,
    actor_global_id: int,
    admin_id: int,
    admin_role: str,
) -> dict[str, Any]:
    row = (await crud.lock_nft_order(db, {"order_id": order_id})).mappings().first()
    if row is None or row["type"] != "NFT":
        raise IssuedNftNumberError("NFT_REQUEST_NOT_FOUND")
    extra = row.get("extra")
    delivery = extra.get("nft_delivery") if isinstance(extra, dict) else None
    if row["status"] not in ISSUED_STATUSES or not isinstance(delivery, dict):
        raise IssuedNftNumberError("NFT_ISSUED_NUMBER_UNAVAILABLE")
    issued = _issued_number(delivery)
    if issued is None:
        raise IssuedNftNumberError("NFT_ISSUED_NUMBER_UNAVAILABLE")
    previous, revision = issued
    request_digest = sha256(json.dumps(
        [actor_global_id, expected_revision, number, reason], ensure_ascii=False,
    ).encode()).hexdigest()
    receipt = extra.get("issued_number_correction")
    if isinstance(receipt, dict) and receipt.get("key") == idempotency_key:
        if receipt.get("request") != request_digest:
            raise IssuedNftNumberError("NFT_ISSUED_NUMBER_KEY_CONFLICT")
        return {"order_id": str(order_id), "number": previous, "revision": revision}
    if revision != expected_revision:
        raise IssuedNftNumberError("NFT_ISSUED_NUMBER_REVISION_CONFLICT")
    if previous == number:
        raise IssuedNftNumberError("NFT_ISSUED_NUMBER_UNCHANGED")

    revision += 1
    corrected = {
        **extra,
        "nft_delivery": {**delivery, "issued_number": number, "number_revision": revision},
        "issued_number_correction": {"key": idempotency_key, "request": request_digest},
    }
    await crud.write_issued_number_correction(db, {
        "order_id": order_id, "extra": json.dumps(corrected, ensure_ascii=False),
    })
    await AdminLogger.write(
        db,
        actor_global_id=actor_global_id,
        admin_id=admin_id,
        action="vip_nft_issued_number_corrected",
        entity="shop_order",
        entity_id=order_id,
        details=reason,
        before={"number": previous},
        after={"number": number, "revision": revision},
        meta={"admin_role": admin_role, "global_id": f"{int(row['global_id']):010d}"},
        required=True,
    )
    await db.commit()
    return {"order_id": str(order_id), "number": number, "revision": revision}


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
    """Завершить ручную выдачу NFT или отклонить её с обязательной причиной."""

    row = (
        await crud.lock_nft_order(db,
            {"order_id": int(order_id)},
        )
    ).mappings().first()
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

    note = str(reason or "").strip()
    if not note:
        raise ValueError("NFT_REQUEST_REASON_REQUIRED")
    delivery_hash = str(delivery_tx_hash or "").strip() or None
    if decision == "rejected" and delivery_hash:
        raise ValueError("NFT_REQUEST_REJECTED_DELIVERY_HASH_FORBIDDEN")

    extra = row.get("extra") or {}
    if not isinstance(extra, dict):
        extra = {}
    now = datetime.now(UTC).isoformat()
    extra = dict(extra)
    extra["nft_delivery"] = {
        "decision": decision,
        "reason": note,
        "delivery_tx_hash": delivery_hash,
        "decided_by_global_id": f"{int(actor_global_id):010d}",
        "decided_at": now,
    }

    await crud.write_nft_order_decision(db,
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
            else "Заявка отклонена. Оплата не возвращается автоматически."
        ),
    }
