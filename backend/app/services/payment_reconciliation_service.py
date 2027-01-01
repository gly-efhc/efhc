from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from app.crud import payment_reconciliation_crud as crud
from app.deps import d8
from app.domain.finance.external_amounts import (
    external_amount_from_atomic,
)
from app.domain.finance.shop_payment_window import (
    confirmation_deadline,
    shop_payment_window_error,
)
from app.identity.types import global_id_to_database, parse_global_id
from app.lib.ton_address import canonicalize_ton_address
from app.services.financial_execution_window import (
    validate_external_financial_execution,
)
from app.services.intent_payload_parsing_service import (
    parse_intent_payload,
)
from app.services.transactions_service import (
    credit_user_from_bank_nocommit,
)
from sqlalchemy.ext.asyncio import AsyncSession

from .confirm__path__guards_service import (
    guard_amount_exact_d8,
    guard_asset_exact,
    guard_destination_exact,
)
from .shop_payment_tx_hash_lock_service import acquire_tx_hash_lock


@dataclass(frozen=True)
class ConfirmPaymentResult:
    status: str
    note: str | None = None


class _ShopSettlementRejected(Exception):
    (
        'Expected rejection that must first roll back settlement '
        'mutations.'
    )

    def __init__(self, status: str, note: str) -> None:
        super().__init__(note)
        self.status = status
        self.note = note


def _shop_destination_matches(
    to_address: object, expected_to: object
) -> bool:
    """Compare account identity, not TON display/address flags.

    The intent keeps its original configured receiver, while the SDK
    supplies canonical raw addresses. Both must parse strictly.
    """
    try:
        return canonicalize_ton_address(
            to_address
        ) == canonicalize_ton_address(expected_to)
    except ValueError:
        return False


async def confirm_payment_intent(
    db: AsyncSession,
    *,
    intent_id: int,
    global_id: str,
    provider_tg_id: int | None,
    purpose: str,
    payload: str,
    tx_hash: str,
    amount_asset: Decimal | None,
    asset: str,
    external_amount_atomic: int | str | None = None,
    external_decimals: int | None = None,
    to_address: str,
    observed_payer_wallet: str | None = None,
    trusted_operation_at: datetime | None,
    server_first_seen_at: datetime | None,
    status_credited: str,
    status_paid_auto: str,
    status_error_memo: str,
    status_error_sys: str,
    status_pending_manual: str,
    item_type_efhc_package: str,
    item_type_nft_vip: str,
    now_func: Callable[[], Any],
    logger_obj: Any,
    credit_user_from_bank_fn: Callable[..., Any] | None = None,
) -> ConfirmPaymentResult:
    (
        'Caller-owned settlement; persist inbox outcome before root '
        'commit.'
    )
    owner_global_id = parse_global_id(global_id)
    owner_global_id_db = global_id_to_database(owner_global_id)
    owner_global_id_text = str(owner_global_id)
    credit_fn = credit_user_from_bank_fn
    row = (
        (
            await crud.lock_intent_for_confirmation(
                db,
                {
                    "iid": int(intent_id),
                    "global_id": owner_global_id_db,
                    "p": str(payload),
                },
            )
        )
        .mappings()
        .first()
    )
    if not row:
        return ConfirmPaymentResult(
            status_error_memo,
            "intent_not_found",
        )

    status_val = str(row.get("status") or "").upper()
    existing_tx_hash = str(row.get("external_tx_hash") or "").strip()
    incoming_tx_hash = str(tx_hash or "").strip()

    # P0 порядок внешнего финансового события:
    # trusted time -> 10-day barrier -> replay/idempotency -> mutation
    # -> ledger.
    time_decision = validate_external_financial_execution(
        trusted_operation_at=trusted_operation_at,
        server_first_seen_at=server_first_seen_at,
        now=now_func(),
    )
    if not time_decision.allowed:
        return ConfirmPaymentResult(
            status_pending_manual,
            time_decision.code,
        )

    # Единственное исключение из PENDING-only settlement — точный
    # идемпотентный read-through уже подтверждённой той же транзакции.
    if status_val == "CONFIRMED" and (
        existing_tx_hash and existing_tx_hash == incoming_tx_hash
    ):
        if purpose == "shop_external":
            existing_order_status = (
                await crud.read_confirmed_shop_order_status(
                    db,
                    {
                        "global_id": owner_global_id_db,
                        "intent_id": str(int(intent_id)),
                        "payload": str(payload),
                    },
                )
            ).scalar()
            if str(existing_order_status or "") in {
                "PAID_PENDING_MANUAL",
                "APPROVED",
            }:
                return ConfirmPaymentResult(status_pending_manual, None)
            return ConfirmPaymentResult(status_paid_auto, None)
        return ConfirmPaymentResult(status_credited, None)

    # Operational Shop expiry releases the checkout lane, not a
    # proven timely payment. Other purposes and all canceled or
    # conflicting statuses remain fail-closed.
    expired_shop_tail = (
        status_val == "EXPIRED"
        and purpose == "shop_external"
        and row.get("purpose") == "shop_external"
        and row.get("external_tx_hash") is None
    )
    if status_val != "PENDING" and not expired_shop_tail:
        return ConfirmPaymentResult(
            status_pending_manual,
            "INTENT_NOT_PENDING",
        )

    expires_at = row.get("expires_at")
    now_value = time_decision.checked_at
    payment_time = time_decision.trusted_operation_at
    if expires_at is None or payment_time is None:
        return ConfirmPaymentResult(
            status_pending_manual,
            "INTENT_EXPIRY_MISSING",
        )
    try:
        is_expired = bool(expires_at <= payment_time)
    except TypeError:
        # Compatibility с SQLite fixtures: ISO-текст сравниваем через
        # нормализованное строковое представление, production PostgreSQL
        # возвращает timezone-aware datetime.
        is_expired = str(expires_at) <= str(payment_time)
    if is_expired:
        return ConfirmPaymentResult(
            status_pending_manual,
            "INTENT_EXPIRED",
        )

    late_shop_tail = False
    if purpose == "shop_external":
        issued_at = row.get("created_at")
        first_seen = time_decision.server_first_seen_at
        if (
            not isinstance(issued_at, datetime)
            or issued_at.tzinfo is None
            or not isinstance(expires_at, datetime)
            or expires_at.tzinfo is None
            or first_seen is None
        ):
            return ConfirmPaymentResult(
                status_pending_manual, "INTENT_EXPIRY_MISSING"
            )
        deadline_error = shop_payment_window_error(
            issued_at=issued_at,
            payment_deadline=expires_at,
            paid_at=payment_time,
            first_seen_at=first_seen,
            checked_at=now_value,
        )
        if deadline_error:
            return ConfirmPaymentResult(
                status_pending_manual, deadline_error
            )
        lane_deadline = confirmation_deadline(issued_at)
        late_shop_tail = now_value >= lane_deadline
        if expired_shop_tail:
            expired_at = row.get("updated_at")
            if (
                not late_shop_tail
                or not isinstance(expired_at, datetime)
                or expired_at.tzinfo is None
                or expired_at < lane_deadline
            ):
                return ConfirmPaymentResult(
                    status_pending_manual, "INTENT_NOT_PENDING"
                )

    asset_expected = str(row.get("asset") or "TON").upper()
    asset_guard = guard_asset_exact(
        asset=str(asset or "TON"),
        expected_asset=asset_expected,
    )
    if not asset_guard.ok:
        return ConfirmPaymentResult(
            status_error_sys,
            asset_guard.reason,
        )

    if purpose == "shop_external":
        if not _shop_destination_matches(
            to_address, row.get("to_address")
        ):
            return ConfirmPaymentResult(
                status_error_sys, "DESTINATION_MISMATCH"
            )
    else:
        to_guard = guard_destination_exact(
            to_address=str(to_address or ""),
            expected_to=str(row.get("to_address") or ""),
        )
        if not to_guard.ok:
            return ConfirmPaymentResult(status_error_sys, to_guard.reason)

    parsed_payload = parse_intent_payload(str(row.get("payload") or ""))
    if (
        parsed_payload
        and int(parsed_payload.get("payload_version") or 1) >= 2
    ):
        if external_amount_atomic is None:
            return ConfirmPaymentResult(
                status_error_sys, "EXTERNAL_AMOUNT_ATOMIC_REQUIRED"
            )
        try:
            incoming_external = external_amount_from_atomic(
                asset_expected,
                external_amount_atomic,
                require_positive=True,
            )
        except ValueError as exc:
            return ConfirmPaymentResult(status_error_sys, str(exc))
        expected_atomic = int(
            parsed_payload.get("external_amount_atomic") or -1
        )
        expected_decimals = int(
            parsed_payload.get("external_decimals") or -1
        )
        if (
            str(parsed_payload.get("asset") or "").upper()
            != asset_expected
            or incoming_external.atomic != expected_atomic
            or incoming_external.decimals != expected_decimals
            or (
                external_decimals is not None
                and int(external_decimals) != expected_decimals
            )
        ):
            return ConfirmPaymentResult(
                status_error_sys, "EXTERNAL_AMOUNT_ATOMIC_MISMATCH"
            )
    else:
        # Legacy v1 compatibility only. New EFHC2 intents never use D8
        # for
        # TON/USDT settlement authority.
        if amount_asset is None:
            return ConfirmPaymentResult(
                status_error_sys, "AMOUNT_REQUIRED"
            )
        amount_guard = guard_amount_exact_d8(
            amount_asset=amount_asset,
            expected_d8=row.get("amount_asset_d8") or 0,
        )
        if not amount_guard.ok:
            return ConfirmPaymentResult(
                status_error_sys,
                amount_guard.reason,
            )

    tx_row = (
        await crud.find_conflicting_intent_tx_hash(
            db,
            {"h": str(tx_hash), "iid": int(intent_id)},
        )
    ).first()
    if tx_row:
        return ConfirmPaymentResult(
            status_error_sys,
            "TX_HASH_ALREADY_USED",
        )

    if purpose == "deposit_efhc":
        lock_ok = await acquire_tx_hash_lock(
            db,
            tx_hash=str(tx_hash),
            purpose=str(purpose),
            intent_id=int(intent_id),
            global_id=owner_global_id_text,
            trusted_operation_at=time_decision.trusted_operation_at,
            server_first_seen_at=time_decision.server_first_seen_at,
            order_id=None,
        )
        if not lock_ok:
            logger_obj.error(
                "deposit confirm blocked: tx_hash lock conflict "
                "(intent_id=%s global_id=%s tx_hash=%r)",
                intent_id,
                global_id,
                tx_hash,
            )
            return ConfirmPaymentResult(
                status_error_sys,
                "TX_HASH_LOCK_CONFLICT",
            )

        if status_val != "CONFIRMED":
            await crud.mark_intent_confirmed(
                db,
                {
                    "iid": int(intent_id),
                    "h": str(tx_hash),
                    "now": now_func(),
                },
            )
        efhc_amt = d8(row.get("efhc_amount_d8") or 0)
        credit_meta = {
            "domain": "efhc_external_deposit",
            "intent_id": int(intent_id),
            "tx_hash": str(tx_hash),
            "external_settlement": "received",
            "settlement_status": "confirmed",
            "bank_counterparty": "BANK_EFHC",
        }
        credit_idempotency_key = (
            f"intent:{intent_id}:confirm:{str(tx_hash)}"
        )
        if credit_fn is None:
            # Единственная явная DB-граница canonical transactions
            # service.
            await credit_user_from_bank_nocommit(
                db,
                global_id=owner_global_id_db,
                amount_efhc=efhc_amt,
                reason="deposit_efhc_confirm",
                idempotency_key=credit_idempotency_key,
                meta=credit_meta,
            )
        else:
            # Compatibility/dependency seam получает только внешний
            # string ID.
            await credit_fn(
                db,
                global_id=owner_global_id_text,
                amount_efhc=efhc_amt,
                reason="deposit_efhc_confirm",
                idempotency_key=credit_idempotency_key,
                meta=credit_meta,
            )
        return ConfirmPaymentResult(status_credited, None)

    if purpose == "shop_external":
        o = (
            (
                await crud.read_pending_shop_order(
                    db,
                    {
                        "global_id": owner_global_id_db,
                        "m": str(payload),
                    },
                )
            )
            .mappings()
            .first()
        )
        if not o:
            logger_obj.warning(
                "shop_external confirm blocked: "
                "pending order not found "
                "(intent_id=%s global_id=%s payload=%r tx_hash=%r)",
                intent_id,
                global_id,
                payload,
                tx_hash,
            )
            return ConfirmPaymentResult(
                status_pending_manual,
                "PENDING_ORDER_NOT_FOUND",
            )

        extra_json = o.get("extra_json") or {}
        legacy_order_shape = not bool(extra_json)

        # Extending settlement past checkout expiry is allowed only
        # for the complete, immutable owner/order/intent atomic snapshot.
        # A conflicting or legacy shape remains manual.
        if late_shop_tail and (
            not isinstance(extra_json, dict)
            or row.get("purpose") != "shop_external"
            or row.get("external_tx_hash") is not None
            or o.get("tx_hash") is not None
            or o.get("paid_at") is not None
            or not row.get("idempotency_key")
            or o.get("idempotency_key") != row.get("idempotency_key")
            or str(extra_json.get("intent_id") or "") != str(intent_id)
            or extra_json.get("payment_intent_kind") != "shop_external"
            or extra_json.get("payment_owner_global_id")
            != owner_global_id_text
            or not extra_json.get("payer_wallet_address")
            or extra_json.get("wallet_abort") is not None
            or extra_json.get("payment_method") != asset_expected
            or not parsed_payload
            or int(parsed_payload.get("payload_version") or 1) < 2
            or str(extra_json.get("external_amount_atomic"))
            != str(parsed_payload.get("external_amount_atomic"))
            or str(extra_json.get("external_decimals"))
            != str(parsed_payload.get("external_decimals"))
            or not _shop_destination_matches(
                extra_json.get("to_address"),
                row.get("to_address"),
            )
        ):
            return ConfirmPaymentResult(
                status_pending_manual, "SHOP_TAIL_LINK_MISMATCH"
            )

        # Sender comes only from the watcher-confirmed chain event.
        # Old orders without payer snapshots retain compatibility.
        # New storefront orders bind the explicit payer before commit.
        if "payer_wallet_address" in extra_json:
            try:
                recorded_payer = canonicalize_ton_address(
                    extra_json["payer_wallet_address"]
                )
                observed_payer = canonicalize_ton_address(
                    observed_payer_wallet
                )
                payer_matches = recorded_payer == observed_payer
            except ValueError:
                payer_matches = False
            if not payer_matches:
                return ConfirmPaymentResult(
                    status_pending_manual, "SHOP_PAYER_MISMATCH"
                )

        async def _set_order_error(msg: str) -> None:
            await crud.set_shop_order_error(
                db,
                {"oid": int(o["order_id"]), "msg": str(msg)},
            )

        extra_sku = str(extra_json.get("sku") or "").strip()
        extra_item_type = str(extra_json.get("item_type") or "").strip()
        extra_method = (
            str(extra_json.get("payment_method") or "").strip().upper()
        )
        extra_canonical_memo = str(
            extra_json.get("canonical_memo") or ""
        ).strip()
        extra_intent_payload = str(
            extra_json.get("intent_payload") or ""
        ).strip()
        extra_owner_global = str(
            extra_json.get("payment_owner_global_id") or ""
        ).strip()
        extra_owner_tg = str(
            extra_json.get("payment_owner_tg_id") or ""
        ).strip()
        if (
            not extra_sku
            or not extra_item_type
            or not extra_canonical_memo
            or not extra_intent_payload
            or not (extra_owner_global or extra_owner_tg)
        ):
            if not legacy_order_shape:
                logger_obj.warning(
                    "shop_external confirm blocked: "
                    "order extra snapshot is incomplete "
                    "(intent_id=%s order_id=%s)",
                    intent_id,
                    int(o["order_id"]),
                )
                await _set_order_error(
                    "ORDER_EXTRA_SNAPSHOT_INCOMPLETE"
                )
                return ConfirmPaymentResult(
                    status_pending_manual,
                    "ORDER_EXTRA_SNAPSHOT_INCOMPLETE",
                )
            extra_intent_payload = str(payload)
            extra_owner_global = owner_global_id_text
            extra_owner_tg = (
                str(int(provider_tg_id))
                if provider_tg_id is not None
                else ""
            )
            if str(o.get("order_type") or "") == "EFHC":
                extra_item_type = str(item_type_efhc_package)
                qty_raw = o.get("quantity_efhc")
                qty_int = int(Decimal(str(qty_raw or "0")))
                extra_canonical_memo = (
                    f"SKU:EFHC|Q:{qty_int}|G:{owner_global_id_text}"
                )
            elif str(o.get("order_type") or "") == "NFT":
                extra_item_type = str(item_type_nft_vip)
                extra_canonical_memo = (
                    f"SKU:NFT_VIP|Q:1|G:{owner_global_id_text}"
                )

        if extra_intent_payload != str(payload):
            logger_obj.warning(
                "shop_external confirm blocked: "
                "intent payload snapshot mismatch "
                "(intent_id=%s order_id=%s)",
                intent_id,
                int(o["order_id"]),
            )
            await _set_order_error("INTENT_PAYLOAD_SNAPSHOT_MISMATCH")
            return ConfirmPaymentResult(
                status_pending_manual,
                "INTENT_PAYLOAD_SNAPSHOT_MISMATCH",
            )

        owner_matches = extra_owner_global == owner_global_id_text
        historical_provider_owner_only = bool(
            not extra_owner_global and extra_owner_tg
        )
        if (
            not owner_matches
            and historical_provider_owner_only
            and provider_tg_id is not None
        ):
            owner_matches = extra_owner_tg == str(int(provider_tg_id))
        if not owner_matches:
            logger_obj.warning(
                "shop_external confirm blocked: payment owner mismatch "
                "(intent_id=%s order_id=%s)",
                intent_id,
                int(o["order_id"]),
            )
            await _set_order_error("PAYMENT_OWNER_MISMATCH")
            return ConfirmPaymentResult(
                status_pending_manual,
                "PAYMENT_OWNER_MISMATCH",
            )

        if late_shop_tail and (
            (
                str(o.get("order_type") or "") == "EFHC"
                and extra_item_type != item_type_efhc_package
            )
            or (
                str(o.get("order_type") or "") == "NFT"
                and extra_item_type not in {
                    item_type_nft_vip,
                    "NFT_VIP_SELECTED_PRICE",
                    "NFT_VIP_NUMBER",
                }
            )
            or str(o.get("order_type") or "") not in {"EFHC", "NFT"}
        ):
            return ConfirmPaymentResult(
                status_pending_manual, "SHOP_TAIL_LINK_MISMATCH"
            )

        if extra_item_type == item_type_efhc_package:
            intent_efhc_amount = d8(row.get("efhc_amount_d8") or 0)
            order_efhc_amount = d8(o.get("quantity_efhc") or 0)
            if (
                (
                    intent_efhc_amount > d8("0")
                    and intent_efhc_amount != order_efhc_amount
                )
                or (late_shop_tail and intent_efhc_amount <= d8("0"))
            ):
                await _set_order_error("EFHC_AMOUNT_SNAPSHOT_MISMATCH")
                return ConfirmPaymentResult(
                    status_pending_manual,
                    "EFHC_AMOUNT_SNAPSHOT_MISMATCH",
                )

        selected_vip_item_row = None
        selected_vip_item_extra: dict[str, Any] | None = None
        if extra_item_type == "NFT_VIP_NUMBER":
            selected_vip_item_row = (
                (
                    await crud.lock_vip_number_item(
                        db,
                        {"sku": extra_sku},
                    )
                )
                .mappings()
                .first()
            )
            if selected_vip_item_row is None:
                await _set_order_error("VIP_NUMBER_ITEM_NOT_FOUND")
                return ConfirmPaymentResult(
                    status_pending_manual,
                    "VIP_NUMBER_ITEM_NOT_FOUND",
                )
            raw_item_extra = selected_vip_item_row.get("extra") or {}
            if not isinstance(raw_item_extra, dict):
                await _set_order_error("VIP_NUMBER_STATE_INVALID")
                return ConfirmPaymentResult(
                    status_pending_manual,
                    "VIP_NUMBER_STATE_INVALID",
                )
            selected_vip_item_extra = dict(raw_item_extra)
            reservation = selected_vip_item_extra.get(
                "vip_number_reservation"
            )
            if not isinstance(reservation, dict):
                await _set_order_error("VIP_NUMBER_RESERVATION_MISSING")
                return ConfirmPaymentResult(
                    status_pending_manual,
                    "VIP_NUMBER_RESERVATION_MISSING",
                )
            reservation_expires_raw = str(
                reservation.get("expires_at") or ""
            )
            try:
                reservation_expires = datetime.fromisoformat(
                    reservation_expires_raw.replace("Z", "+00:00")
                )
            except ValueError:
                reservation_expires = None
            reservation_ok = bool(
                reservation_expires is not None
                and reservation_expires.tzinfo is not None
                and reservation_expires > now_value
                and str(reservation.get("global_id") or "")
                == owner_global_id_text
                and int(reservation.get("order_id") or 0)
                == int(o["order_id"])
                and int(reservation.get("intent_id") or 0)
                == int(intent_id)
                and str(reservation.get("idempotency_key") or "")
                == str(o.get("idempotency_key") or "")
            )
            if not reservation_ok:
                await _set_order_error(
                    "VIP_NUMBER_RESERVATION_MISMATCH"
                )
                return ConfirmPaymentResult(
                    status_pending_manual,
                    "VIP_NUMBER_RESERVATION_MISMATCH",
                )
            preexisting_claim = selected_vip_item_extra.get(
                "vip_number_claim"
            )
            if isinstance(preexisting_claim, dict):
                same_preexisting_claim = (
                    str(preexisting_claim.get("global_id") or "")
                    == owner_global_id_text
                    and int(preexisting_claim.get("order_id") or 0)
                    == int(o["order_id"])
                    and int(preexisting_claim.get("intent_id") or 0)
                    == int(intent_id)
                )
                if not same_preexisting_claim:
                    await _set_order_error("VIP_NUMBER_CLAIM_CONFLICT")
                    return ConfirmPaymentResult(
                        status_pending_manual,
                        "VIP_NUMBER_CLAIM_CONFLICT",
                    )

        expected_canonical_memos: set[str] = set()
        if extra_item_type == item_type_efhc_package:
            qty_raw = o.get("quantity_efhc")
            qty_int = int(Decimal(str(qty_raw or "0")))
            expected_canonical_memos.add(
                f"SKU:EFHC|Q:{qty_int}|G:{owner_global_id_text}"
            )
            expected_canonical_memos.add(
                f"SKU:EFHC|Q:{qty_int}|GID:{owner_global_id_text}"
            )
            if provider_tg_id is not None:
                expected_canonical_memos.add(
                    f"SKU:EFHC|Q:{qty_int}|TG:{int(provider_tg_id)}"
                )
        elif extra_item_type in {
            item_type_nft_vip,
            "NFT_VIP_SELECTED_PRICE",
            "NFT_VIP_NUMBER",
        }:
            expected_canonical_memos.add(
                f"SKU:NFT_VIP|Q:1|G:{owner_global_id_text}"
            )
            expected_canonical_memos.add(
                f"SKU:NFT_VIP|Q:1|GID:{owner_global_id_text}"
            )
            if provider_tg_id is not None:
                expected_canonical_memos.add(
                    f"SKU:NFT_VIP|Q:1|TG:{int(provider_tg_id)}"
                )

        if (
            expected_canonical_memos
            and extra_canonical_memo not in expected_canonical_memos
        ):
            logger_obj.warning(
                "shop_external confirm blocked: "
                "canonical memo mismatch "
                "(intent_id=%s order_id=%s got=%r expected=%r)",
                intent_id,
                int(o["order_id"]),
                extra_canonical_memo,
                sorted(expected_canonical_memos),
            )
            await _set_order_error("CANONICAL_MEMO_MISMATCH")
            return ConfirmPaymentResult(
                status_pending_manual,
                "CANONICAL_MEMO_MISMATCH",
            )

        if extra_method and extra_method != asset_expected:
            logger_obj.warning(
                "shop_external confirm blocked: "
                "payment method mismatch "
                "(intent_id=%s order_id=%s got=%r expected=%r)",
                intent_id,
                int(o["order_id"]),
                extra_method,
                asset_expected,
            )
            await _set_order_error("PAYMENT_METHOD_MISMATCH")
            return ConfirmPaymentResult(
                status_pending_manual,
                "PAYMENT_METHOD_MISMATCH",
            )

        # A rejected settlement must not leave a durable claim or paid
        # row.
        # Keep diagnostics outside the savepoint; root commit stays with
        # Watcher.
        try:
            async with db.begin_nested():
                lock_ok = await acquire_tx_hash_lock(
                    db,
                    tx_hash=str(tx_hash),
                    purpose=str(purpose),
                    intent_id=int(intent_id),
                    global_id=owner_global_id_text,
                    trusted_operation_at=time_decision.trusted_operation_at,
                    server_first_seen_at=time_decision.server_first_seen_at,
                    order_id=int(o["order_id"]),
                )
                if not lock_ok:
                    logger_obj.error(
                        (
                            'shop_external confirm blocked: tx_hash '
                            'lock conflict (intent_id=%s order_id=%s '
                            'global_id=%s tx_hash=%r)'
                        ),
                        intent_id,
                        int(o["order_id"]),
                        global_id,
                        tx_hash,
                    )
                    raise _ShopSettlementRejected(
                        status_error_sys,
                        "confirm__path__guard_failed",
                    )

                row_paid = (
                    (
                        await crud.mark_shop_order_paid(
                            db,
                            {
                                "h": str(tx_hash),
                                "oid": int(o["order_id"]),
                            },
                        )
                    )
                    .mappings()
                    .first()
                )
                if not row_paid:
                    logger_obj.warning(
                        "shop_external confirm blocked: "
                        "order update not applied "
                        "(intent_id=%s order_id=%s tx_hash=%r)",
                        intent_id,
                        int(o["order_id"]),
                        tx_hash,
                    )
                    raise _ShopSettlementRejected(
                        status_pending_manual,
                        "ORDER_UPDATE_NOT_APPLIED",
                    )

                if (
                    selected_vip_item_row is not None
                    and selected_vip_item_extra is not None
                ):
                    claim = selected_vip_item_extra.get(
                        "vip_number_claim"
                    )
                    if isinstance(claim, dict):
                        same_claim = (
                            str(claim.get("global_id") or "")
                            == owner_global_id_text
                            and int(claim.get("order_id") or 0)
                            == int(o["order_id"])
                            and int(claim.get("intent_id") or 0)
                            == int(intent_id)
                        )
                        if not same_claim:
                            raise _ShopSettlementRejected(
                                status_pending_manual,
                                "VIP_NUMBER_CLAIM_CONFLICT",
                            )
                    else:
                        selected_vip_item_extra["vip_number_claim"] = {
                            "global_id": owner_global_id_text,
                            "idempotency_key": str(
                                o.get("idempotency_key") or ""
                            ),
                            "order_id": int(o["order_id"]),
                            "intent_id": int(intent_id),
                            "claimed_at": now_value.isoformat(),
                        }
                        selected_vip_item_extra["status"] = "sold"
                        await crud.write_vip_number_claim(
                            db,
                            {
                                "extra": json.dumps(
                                    selected_vip_item_extra
                                ),
                                "now": now_value,
                                "item_id": int(
                                    selected_vip_item_row["id"]
                                ),
                            },
                        )

                if status_val != "CONFIRMED":
                    await crud.mark_intent_confirmed(
                        db,
                        {
                            "iid": int(intent_id),
                            "h": str(tx_hash),
                            "now": now_func(),
                        },
                    )

                order_type = str(row_paid.get("order_type") or "")
                quantity_efhc = row_paid.get("quantity_efhc")
                if order_type == "EFHC" and quantity_efhc is not None:
                    qty = d8(Decimal(str(quantity_efhc)))
                    if qty > d8("0"):
                        if credit_fn is None:
                            # Канонический writer принимает физический
                            # BIGINT только
                            # на явной DB-границе; внешний payment owner
                            # остаётся
                            # десятизначной строкой global_id.
                            await credit_user_from_bank_nocommit(
                                db,
                                global_id=owner_global_id_db,
                                amount_efhc=qty,
                                reason="shop_external_efhc_confirm",
                                idempotency_key=f"intent:{intent_id}:shop_credit",
                            )
                        else:
                            # Compatibility/dependency seam получает
                            # только внешний
                            # десятизначный global_id и не становится
                            # вторым writer.
                            await credit_fn(
                                db,
                                global_id=owner_global_id_text,
                                amount_efhc=qty,
                                reason="shop_external_efhc_confirm",
                                idempotency_key=f"intent:{intent_id}:shop_credit",
                            )
                return ConfirmPaymentResult(
                    status_pending_manual
                    if order_type == "NFT"
                    else status_paid_auto,
                    None,
                )
        except _ShopSettlementRejected as exc:
            await _set_order_error(exc.note)
            return ConfirmPaymentResult(exc.status, exc.note)

    return ConfirmPaymentResult(
        status_error_sys,
        "unsupported_confirm_purpose",
    )
