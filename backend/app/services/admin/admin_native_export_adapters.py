(
    'Read-only adapters for the shared server-side native Admin '
    'export.\n\nThese use existing domain read services and bounded '
    'pages; no browser rows,\narbitrary SQL, extra public fields, or '
    'writes are accepted.\n'
)

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from app.core.database_core import db_session
from app.lib.ton_address import (
    TonAddressError,
    canonicalize_ton_address,
)
from app.services.admin.admin_bonus_service import AdminBonusesService
from app.services.admin.admin_economy_monthly_export import (
    economy_month_rows,
    economy_year_rows,
)
from app.services.admin.admin_deposit_read_service import list_inbox
from app.services.admin.admin_referral_scope_service import (
    selected_referral_logs,
    selected_referral_summary,
)
from app.services.admin.admin_withdrawals_service import (
    WithdrawalFilters,
    WithdrawalsService,
)
from app.services.nft_check_service import NftCheckService
from app.services.referral_service import get_referral_level_steps
from app.services.shop_service import (
    admin_list_orders,
    admin_verified_vip_map_stock,
)

if TYPE_CHECKING:
    from app.services.admin.admin_native_log_export import (
        AdminNativeExportRequest,
    )


@dataclass
class NativeAdapter:
    headers: list[str]
    rows: AsyncIterator[list[Any]]
    metadata: dict[str, Any]
    filename: str
    sheet: str
    csv_delimiter: str = ","
    csv_bom: bool = False
    csv_quote_all: bool = False


def _owner(request: AdminNativeExportRequest) -> int | None:
    return (
        int(request.global_id)
        if request.global_id is not None
        else None
    )


def _proof(request: AdminNativeExportRequest, returned: object) -> None:
    if (
        request.global_id is not None
        and str(returned or "") != request.global_id
    ):
        raise RuntimeError("ADMIN_LOG_EXPORT_SCOPE_VIOLATION")


def _value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return value


async def _bounded(
    request: AdminNativeExportRequest, rows: AsyncIterator[list[Any]]
) -> AsyncIterator[list[Any]]:
    remaining = None if request.rows == "all" else int(request.rows)
    try:
        async for row in rows:
            yield [_value(value) for value in row]
            if remaining is not None:
                remaining -= 1
                if remaining == 0:
                    return
    finally:
        close = getattr(rows, "aclose", None)
        if close is not None:
            await close()


async def _bonus_rows(
    request: AdminNativeExportRequest,
) -> AsyncIterator[list[Any]]:
    labels = {
        "tasks": "За задания",
        "referrals": "За рефералов",
        "manual": "Вручную администратором",
    }
    offset = 0
    last_key: tuple[str, int] | None = None
    tied_events: set[str] = set()
    while True:
        async with db_session() as db:
            page = await AdminBonusesService.list_activity(
                db,
                source=request.bonus_source,
                global_id=_owner(request),
                date_from=request.date_from,
                date_to=request.date_to,
                limit=200,
                offset=offset,
            )
        if not page.ok or page.offset != offset:
            raise RuntimeError("ADMIN_LOG_EXPORT_INVALID_PAGE")
        for item in page.items:
            _proof(request, item.global_id)
            key = (
                item.created_at,
                int(item.event_key.rsplit(":", 1)[-1]),
            )
            if last_key is not None and key > last_key:
                raise RuntimeError("ADMIN_LOG_EXPORT_CURSOR_LOOP")
            if key != last_key:
                tied_events.clear()
            if item.event_key in tied_events:
                raise RuntimeError("ADMIN_LOG_EXPORT_CURSOR_LOOP")
            tied_events.add(item.event_key)
            last_key = key
            yield [
                item.global_id,
                item.created_at,
                labels[item.source],
                item.amount,
                item.reason,
                item.username,
                item.admin_global_id,
            ]
        if len(page.items) < page.limit:
            break
        offset += len(page.items)


async def _referral_rows(
    request: AdminNativeExportRequest,
) -> AsyncIterator[list[Any]]:
    assert request.global_id is not None
    async with db_session() as db:
        summary = await selected_referral_summary(
            db, global_id=request.global_id
        )
    items = summary.get("items", [])
    if len(items) != 1:
        raise RuntimeError("ADMIN_REFERRAL_EXPORT_SCOPE_UNPROVEN")
    row = items[0]
    _proof(request, row.get("inviter_global_id"))
    active, inactive = (
        int(row["active_count"]),
        int(row["inactive_count"]),
    )
    level = max(
        (
            step.level
            for step in get_referral_level_steps()
            if active >= step.required_active
        ),
        default=0,
    )
    yield [
        "summary",
        request.global_id,
        active,
        inactive,
        active + inactive,
        level,
        row["total_bonus_efhc"],
        "",
        "",
        "",
        "",
        "",
    ]
    cursor: str | None = None
    detail_active = detail_inactive = 0
    while True:
        async with db_session() as db:
            page = await selected_referral_logs(
                db,
                global_id=request.global_id,
                limit=200,
                cursor=cursor,
            )
        _proof(request, page.get("global_id"))
        for item in page["items"]:
            _proof(request, item.get("inviter_global_id"))
            if item["status"] == "active":
                detail_active += 1
            else:
                detail_inactive += 1
            yield [
                "detail",
                request.global_id,
                "",
                "",
                "",
                "",
                "",
                item["invitee_global_id"],
                item["status"],
                item["invited_at"],
                item.get("activated_at"),
                "yes" if item["reward_recorded"] else "no",
            ]
        following = page.get("next_cursor")
        if not following:
            break
        if following == cursor or not page["items"]:
            raise RuntimeError("ADMIN_LOG_EXPORT_CURSOR_LOOP")
        cursor = following
    if (detail_active, detail_inactive) != (active, inactive):
        raise RuntimeError(
            "ADMIN_REFERRAL_EXPORT_CHANGED_DURING_PREPARATION"
        )


async def _withdrawal_rows(
    request: AdminNativeExportRequest,
) -> AsyncIterator[list[Any]]:
    offset = 0
    last_id: int | None = None
    while True:
        async with db_session() as db:
            items = await WithdrawalsService.list_withdrawals(
                db,
                filters=WithdrawalFilters(
                    global_id=request.global_id,
                    limit=500,
                    offset=offset,
                ),
            )
        for item in items:
            _proof(request, item.global_id)
            key = int(item.id)
            if last_id is not None and key >= last_id:
                raise RuntimeError("ADMIN_LOG_EXPORT_CURSOR_LOOP")
            last_id = key
            yield [
                str(item.id),
                item.global_id,
                item.amount_efhc,
                item.status,
                item.is_vip,
                item.payout_asset,
                item.external_address,
                item.tx_hash,
                item.created_at,
                item.processed_at,
                item.error_message,
                item.tonconnect_transport_kind,
                item.jetton_master_address,
                item.jetton_decimals,
                item.fee_message_ton_amount,
            ]
        if len(items) < 500:
            break
        offset += len(items)


_VIP_STATUSES = {
    "PAID_PENDING_MANUAL",
    "APPROVED",
    "FULFILLED",
    "REJECTED",
}
_VIP_NUMBER = re.compile(r"^(?!0000)[0-9]{4}$")
_REASON_NUMBER = re.compile(
    r"(?:^|\s)\[VIP_NUMBER:([0-9]{4})\](?:\s|$)", re.IGNORECASE
)


def _paid_order(item: dict[str, Any]) -> bool:
    return bool(item.get("paid_at") and item.get("paid_asset")
                and item.get("paid_amount"))


def _price_d2(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return "—"
    match = re.fullmatch(r"([0-9]+)(?:\.([0-9]+))?", raw)
    if not match:
        return raw
    fraction = match.group(2) or ""
    if any(char != "0" for char in fraction[2:]):
        return raw
    return match.group(1) + "." + fraction[:2].ljust(2, "0")


async def _shop_rows(
    request: AdminNativeExportRequest,
) -> AsyncIterator[list[Any]]:
    vip = request.scope == "vip_issuance"
    selected_orders = request.scope == "user_orders"
    cursor: str | None = None
    last_boundary: tuple[str, int] | None = None
    while True:
        async with db_session() as db:
            page = await admin_list_orders(
                db,
                limit=200,
                cursor=cursor,
                item_type="NFT" if vip else None,
                global_id=_owner(request),
                include_export_snapshot=vip,
                paid_only=not vip,
            )
        items = page.get("items")
        if not isinstance(items, list):
            raise RuntimeError("ADMIN_LOG_EXPORT_INVALID_PAGE")
        for item in items:
            _proof(request, item.get("global_id"))
            order_id = item.get("order_id") or item.get("id")
            boundary = (
                str(item.get("created_at") or ""),
                int(order_id),
            )
            if last_boundary is not None and boundary >= last_boundary:
                raise RuntimeError("ADMIN_LOG_EXPORT_CURSOR_LOOP")
            last_boundary = boundary
            if vip:
                status = str(item.get("status") or "").strip().upper()
                if status not in _VIP_STATUSES:
                    continue
                if request.global_id is not None:
                    if (
                        request.vip_status == "waiting"
                        and status != "PAID_PENDING_MANUAL"
                    ):
                        continue
                    if (
                        request.vip_status == "issued"
                        and status not in {"APPROVED", "FULFILLED"}
                    ):
                        continue
                    if (
                        request.vip_status == "rejected"
                        and status != "REJECTED"
                    ):
                        continue
                order_wallet = str(
                    item.get("delivery_wallet_address") or ""
                ).strip()
                payer_wallet = str(
                    item.get("payer_wallet_address") or ""
                ).strip()
                for candidate_wallet in (order_wallet, payer_wallet):
                    if candidate_wallet:
                        try:
                            canonicalize_ton_address(candidate_wallet)
                        except TonAddressError:
                            if candidate_wallet == order_wallet:
                                order_wallet = ""
                            if candidate_wallet == payer_wallet:
                                payer_wallet = ""
                wallet = order_wallet or payer_wallet
                wallet_source = (
                    "order"
                    if order_wallet
                    else "payer"
                    if payer_wallet
                    else "missing"
                )
                delivery = item.get("nft_delivery") or {}
                reason = str(delivery.get("reason") or "")
                found = _REASON_NUMBER.search(reason)
                number = (
                    found.group(1)
                    if found and found.group(1) != "0000"
                    else ""
                )
                method = (
                    str(item.get("payment_method") or "")
                    .strip()
                    .upper()
                )
                if method == "TON":
                    method = "GRAM"
                export_status = (
                    "НЕ ВЫДАНО"
                    if status == "PAID_PENDING_MANUAL"
                    else (
                        "ВЫДАНО"
                        if status in {"APPROVED", "FULFILLED"}
                        else "ОТКАЗ"
                    )
                )
                yield [
                    str(order_id),
                    item.get("global_id"),
                    _price_d2(item.get("expected_amount")),
                    method,
                    wallet,
                    wallet_source,
                    number,
                    export_status,
                    item.get("created_at"),
                    item.get("paid_at"),
                    item.get("fulfilled_at"),
                    delivery.get("decided_at"),
                    delivery.get("delivery_tx_hash"),
                    reason,
                ]
            elif _paid_order(item):
                code = item.get("item_code") or item.get("sku")
                order_type = item.get("type") or item.get("item_type")
                if selected_orders:
                    yield [
                        str(order_id),
                        item.get("global_id"),
                        code,
                        item.get("item_title"),
                        order_type,
                        item.get("status"),
                        "GRAM" if item.get("paid_asset") == "TON"
                        else item.get("paid_asset"),
                        item.get("paid_amount"),
                        item.get("tx_hash"),
                        item.get("memo"),
                        item.get("fulfillment_state"),
                        item.get("created_at"),
                        item.get("updated_at"),
                        item.get("paid_at"),
                        item.get("fulfilled_at"),
                    ]
                else:
                    yield [
                        str(order_id),
                        item.get("global_id"),
                        code,
                        order_type,
                        item.get("status"),
                        "GRAM" if item.get("paid_asset") == "TON"
                        else item.get("paid_asset"),
                        item.get("paid_amount"),
                        item.get("tx_hash"),
                        item.get("created_at"),
                        item.get("paid_at"),
                        item.get("fulfilled_at"),
                    ]
        following = page.get("next_cursor")
        if not following:
            break
        if following == cursor or not items:
            raise RuntimeError("ADMIN_LOG_EXPORT_CURSOR_LOOP")
        cursor = following


_DEPOSIT_STATUS = {
    "credited": "Зачислено",
    "pending_manual": "Нужно решение администратора",
    "error_retry": "Временная ошибка — можно повторить",
    "error_network_retry": "Связь с TON временно недоступна",
    "error_user_not_found": "Не найден пользователь",
    "error_bad_memo": "Не удалось понять назначение платежа",
    "parsed": "Распознано — обработка продолжается",
    "received": "Получено — ожидает обработки",
}


def _direct_deposit(item: Any) -> bool:
    return not str(item.parsed_sku or "").strip() and (
        str(item.purpose or "").strip().lower()
        == "direct_efhc_jetton_deposit"
        or str(item.asset or "").strip().upper() in {"EFHC", "EFHCJ"}
        or str(item.memo or "")
        .strip()
        .upper()
        .startswith(("EFHC:", "EFHC|"))
    )


def _wallet_matches(value: Any, expected: str) -> bool:
    if not str(value or "").strip():
        return False
    try:
        return canonicalize_ton_address(
            str(value).strip()
        ) == canonicalize_ton_address(expected)
    except TonAddressError:
        return False


async def _deposit_rows(
    request: AdminNativeExportRequest,
) -> AsyncIterator[list[Any]]:
    wallet = request.wallet_search or ""
    cursor: int | None = None
    while True:
        async with db_session() as db:
            page = await list_inbox(
                db,
                status=None,
                q=None,
                gid=_owner(request),
                cursor_id=cursor,
                safe_limit=100,
            )
        if not page.ok:
            raise RuntimeError("ADMIN_LOG_EXPORT_INVALID_PAGE")
        for item in page.items:
            if not _direct_deposit(item):
                continue
            _proof(request, item.resolved_global_id)
            if wallet and not (
                _wallet_matches(item.from_address, wallet)
                or _wallet_matches(item.to_address, wallet)
            ):
                continue
            yield [
                str(item.id),
                item.tx_hash,
                item.amount,
                _DEPOSIT_STATUS.get(
                    item.status, "Неизвестное состояние"
                ),
                item.resolved_global_id,
                item.from_address,
                item.to_address,
                item.memo,
                item.created_at,
                item.processed_at,
            ]
        following = (
            int(page.next_cursor_id)
            if page.next_cursor_id is not None
            else None
        )
        if following is None:
            break
        if cursor is not None and following >= cursor:
            raise RuntimeError("ADMIN_LOG_EXPORT_CURSOR_LOOP")
        cursor = following


async def _vip_map_rows(
    request: AdminNativeExportRequest,
) -> AsyncIterator[list[Any]]:
    if request.global_id is not None:
        async with db_session() as db:
            owned = await NftCheckService.read_owned_vip_numbers(
                db, int(request.global_id)
            )
        if len(owned) != len(set(owned)) or any(
            not _VIP_NUMBER.fullmatch(number) for number in owned
        ):
            raise RuntimeError("VIP_NUMBER_OWNERSHIP_UNAVAILABLE")
        for number in owned:
            if (
                not request.map_search or request.map_search in number
            ) and request.map_state in {"all", "occupied"}:
                yield [number, "occupied", request.global_id, ""]
        return
    # The current physical stock and catalog settings must both agree.
    async with db_session() as db:
        stock, catalog = await admin_verified_vip_map_stock(db)
    if not stock.fresh:
        raise RuntimeError("VIP_NUMBER_OWNERSHIP_UNAVAILABLE")
    by_number: dict[str, dict[str, Any]] = {}
    collisions: set[str] = set()
    for item in catalog:
        if str(item.get("item_type") or "").upper() != "NFT_VIP_NUMBER":
            continue
        code = str(item.get("sku") or item.get("code") or "")
        match = re.fullmatch(
            r"EFHC_VIP_NFT(?:_ANY)?_NUMBER_([0-9]{4})", code
        )
        if not match or not _VIP_NUMBER.fullmatch(match.group(1)):
            continue
        number = match.group(1)
        if number in by_number:
            collisions.add(number)
        else:
            by_number[number] = item
    for index in range(1, 10_000):
        number = f"{index:04d}"
        selected_item = by_number.get(number)
        status = str((selected_item or {}).get("status") or "")
        state = (
            "occupied"
            if number in stock.occupied
            or status in {"sold", "owned", "issued", "occupied"}
            else "unavailable"
            if number in collisions
            else "not-listed"
            if selected_item is None or status == "not-listed"
            else "available"
            if number in stock.available and status == "live"
            else "unavailable"
        )
        if request.map_search and request.map_search not in number:
            continue
        if request.map_state != "all" and request.map_state != state:
            continue
        yield [number, state, "", ""]


def prepare_other_adapter(
    request: AdminNativeExportRequest, now: datetime
) -> NativeAdapter:
    day, generated = now.date().isoformat(), now.isoformat()
    gid = request.global_id
    scope = request.scope
    meta: dict[str, Any] = {"generated_at": generated, "global_id": gid}
    delimiter, bom, quote_all = ",", False, False
    if scope == "economy_monthly":
        headers = ["Раздел", "Показатель", "Значение", "Единица", "Статус"]
        if request.year is not None:
            rows = economy_year_rows(request.year, now=now)
            meta = {"generated_at": generated, "year": request.year}
            base = f"EFHC_economy_yearly_{request.year}-01-01"
        else:
            assert request.month_start is not None
            rows = economy_month_rows(
                date.fromisoformat(request.month_start), now=now,
            )
            meta = {
                "generated_at": generated, "month": request.month_start,
            }
            base = f"EFHC_economy_monthly_{request.month_start}"
        sheet = "Экономика проекта"
    elif scope == "bonuses":
        assert gid is not None
        headers = [
            "global_id",
            "created_at",
            "source",
            "amount_efhcb",
            "reason",
            "username",
            "admin_global_id",
        ]
        rows = _bonus_rows(request)
        meta.update(
            kind="efhc_admin_bonus_export",
            filters={
                "source": request.bonus_source,
                "period": request.bonus_period,
                "date_from": request.date_from.isoformat()
                if request.date_from
                else None,
                "date_to": request.date_to.isoformat()
                if request.date_to
                else None,
            },
        )
        base, sheet, quote_all = (
            f"EFHC_bonus_{gid}_{day}",
            "Начисления EFHCb",
            True,
        )
    elif scope == "referrals":
        assert gid is not None
        headers = [
            "row_type",
            "global_id",
            "active_count",
            "inactive_count",
            "invited_total",
            "referral_level",
            "total_bonus_efhcb",
            "invitee_global_id",
            "status",
            "invited_at",
            "activated_at",
            "reward_recorded",
        ]
        rows = _referral_rows(request)
        meta.update(
            kind="efhc_admin_referrals_selected",
            scope="selected_global_id",
        )
        base, sheet, bom, quote_all = (
            f"EFHC_referrals_{gid}_{day}",
            "Referrals",
            True,
            True,
        )
    elif scope == "withdrawals":
        headers = [
            "request_id",
            "global_id",
            "amount_efhc",
            "status",
            "is_vip",
            "payout_asset",
            "external_address",
            "tx_hash",
            "created_at",
            "processed_at",
            "error_message",
            "tonconnect_transport_kind",
            "jetton_master_address",
            "jetton_decimals",
            "fee_message_ton_amount",
        ]
        rows = _withdrawal_rows(request)
        meta.update(
            kind="efhc_admin_withdrawals_log",
            statuses=["PENDING", "PAID", "REJECTED", "CANCELED"],
            source="GET /admin/withdrawals paginated server scope",
        )
        base = (
            f"EFHC_withdrawals_global_{gid}_{day}"
            if gid
            else f"EFHC_withdrawals_log_{day}"
        )
        sheet, quote_all = "Выплаты", True
    elif scope == "orders":
        headers = [
            "ShopOrder ID",
            "Global ID",
            "Товар",
            "Тип",
            "Статус",
            "Способ оплаты",
            "Сумма",
            "Хэш транзакции",
            "Создан",
            "Оплачен",
            "Выполнен",
        ]
        rows = _shop_rows(request)
        meta.update(
            kind="efhc_admin_shop_orders_export",
            rows=request.rows,
            paid_only=True,
        )
        base, sheet, delimiter, bom = (
            f"efhc-shop-orders-{day}",
            "Shop orders",
            ";",
            True,
        )
    elif scope == "user_orders":
        assert gid is not None
        headers = [
            "ShopOrder ID",
            "Global ID",
            "Товар",
            "Название",
            "Тип",
            "Статус",
            "Способ оплаты",
            "Сумма",
            "Хэш транзакции",
            "Memo",
            "Fulfillment",
            "Создан",
            "Обновлён",
            "Оплачен",
            "Выполнен",
        ]
        rows = _shop_rows(request)
        meta.update(
            kind="efhc_admin_shop_user_orders_export", paid_only=True
        )
        base, sheet, delimiter, bom = (
            f"efhc-shop-orders-global-{gid}-{day}",
            "User Shop orders",
            ";",
            True,
        )
    elif scope == "vip_issuance":
        headers = [
            "order_id",
            "global_id",
            "price_d2",
            "payment_method",
            "delivery_wallet",
            "wallet_source",
            "nft_number",
            "status",
            "created_at",
            "paid_at",
            "fulfilled_at",
            "decided_at",
            "delivery_tx_hash",
            "decision_reason",
        ]
        rows = _shop_rows(request)
        meta.update(
            kind="efhc_admin_vip_nft_issuance_export",
            status_filter=request.vip_status if gid else "all",
        )
        base = (
            f"efhc-vip-nft-issuance-global-{gid}-{day}"
            if gid
            else f"efhc-vip-nft-issuance-{day}"
        )
        sheet, delimiter, bom = "VIP NFT issuance", ";", True
    elif scope == "deposits":
        headers = [
            "ID",
            "Хэш транзакции",
            "Сумма EFHC",
            "Статус",
            "Global ID",
            "Отправитель",
            "Получатель",
            "Назначение",
            "Получено",
            "Обработано",
        ]
        rows = _deposit_rows(request)
        meta.update(
            kind="efhc_admin_direct_deposits_export",
            search=request.wallet_search or gid,
            rows=request.rows,
        )
        base = (
            f"efhc-direct-deposits-global-{gid}-{day}"
            if gid
            else f"efhc-direct-deposits-{day}"
        )
        sheet, delimiter, bom = "Direct EFHC deposits", ";", True
    elif scope == "vip_map":
        headers = [
            "vip_number",
            "state",
            "global_id",
            "delivery_wallet",
        ]
        rows = _vip_map_rows(request)
        meta.update(
            kind="efhc_admin_vip_number_map_export",
            filter=request.map_state,
            search=request.map_search,
        )
        if gid is None:
            meta.pop("global_id")
        base = (
            f"efhc-vip-number-map-global-{gid}-{day}"
            if gid
            else f"efhc-vip-number-map-{day}"
        )
        sheet, delimiter, bom = "VIP number map", ";", True
    else:
        raise ValueError("ADMIN_LOG_EXPORT_SCOPE_INVALID")
    return NativeAdapter(
        headers,
        _bounded(request, rows),
        meta,
        base + "." + request.format,
        sheet,
        delimiter,
        bom,
        quote_all,
    )
