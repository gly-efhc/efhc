from __future__ import annotations

from typing import Literal, cast

from app.core.database_core import new_session
from app.crud import hub_shop_write_crud as shop_write_crud
from app.crud.hub_shop_write_crud import bind_order_intent_snapshot
from app.identity.shopfront_session import (
    ShopSessionError,
    is_shop_session_claims,
    require_active_shop_source,
)
from app.identity.types import (
    global_id_from_database,
    global_id_to_database,
    parse_global_id,
)
from app.lib.time import utcnow
from app.lib.ton_address import (
    canonicalize_ton_address,
    to_friendly_ton_address,
)
from app.schemas.hub_schemas import BrowserShopCreateIntentOut
from app.schemas.shop_schemas import ShopOrderExternalIn
from app.services.hub_shop_read_service import (
    get_active_intent_truth,
    is_active_handoff_owner,
)
from app.services.intent_payload_parsing_service import (
    parse_intent_payload,
)
from app.services.payment_intents_service import (
    create_intent_shop_external_in_transaction,
)
from app.services.shop_prepayment_store import (
    ShopPreparationActiveError,
)
from app.services.shop_service import (
    ShopFacade,
    bind_vip_number_reservation_in_transaction,
    verified_vip_delivery_wallet,
)
from app.services.transactions_service import (
    IdempotencyPayloadConflictError,
)
from sqlalchemy.ext.asyncio import AsyncSession


class HubShopUseCaseError(Exception):
    def __init__(self, *, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _global_id_db(global_id: str) -> int:
    return cast(int, global_id_to_database(parse_global_id(global_id)))


async def resolve_handoff_owner(
    db,
    claims: dict,
) -> str:
    """Разрешить подписанный handoff в десятизначный global_id."""

    raw_global = claims.get("global_id")
    if raw_global is None:
        raise HubShopUseCaseError(
            status_code=401,
            detail="Invalid handoff identity",
        )
    try:
        if isinstance(raw_global, str):
            canonical_global_id = str(parse_global_id(raw_global))
        else:
            # Короткая совместимость с уже выданными подписанными
            # токенами
            # предыдущего HEAD; новые токены содержат только строку.
            canonical_global_id = str(
                global_id_from_database(raw_global)
            )
        global_id_db = global_id_to_database(
            parse_global_id(canonical_global_id)
        )
    except Exception as err:
        raise HubShopUseCaseError(
            status_code=401,
            detail="Invalid handoff identity",
        ) from err

    active = await is_active_handoff_owner(db, global_id=global_id_db)
    if not active:
        raise HubShopUseCaseError(
            status_code=401,
            detail="Invalid handoff identity",
        )
    if is_shop_session_claims(claims):
        try:
            await require_active_shop_source(db, claims)
        except ShopSessionError as exc:
            raise HubShopUseCaseError(
                status_code=exc.status_code, detail=exc.detail
            ) from exc
    return canonical_global_id


async def create_browser_shop_order(
    *,
    claims: dict,
    sku: str,
    pay_method: str,
    client_nonce: str,
    order_payload: ShopOrderExternalIn,
    payer_wallet: str,
    expected_delivery_wallet: str | None = None,
) -> BrowserShopCreateIntentOut:
    async with new_session() as db:
        global_id = await resolve_handoff_owner(db, claims)
        active_intent = await get_active_intent_truth(
            db=db,
            global_id=global_id,
        )
        if active_intent is not None:
            raise HubShopUseCaseError(
                status_code=409,
                detail=(
                    'Active intent already exists; resume the current '
                    'payment path'
                ),
            )

        svc = ShopFacade(db)
        catalog = await svc.get_catalog(0)
        item = next(
            (
                it
                for it in catalog.items
                if str(it.sku) == sku and bool(it.active)
            ),
            None,
        )
        if item is None:
            raise HubShopUseCaseError(
                status_code=404,
                detail="Storefront item not found",
            )
        if str(getattr(item, "action_mode", "checkout")) != "checkout":
            raise HubShopUseCaseError(
                status_code=409,
                detail="Storefront item uses an external action",
            )
        methods = getattr(item, "methods", None) or {}
        if pay_method not in methods:
            raise HubShopUseCaseError(
                status_code=409,
                detail="Selected pay method is not enabled for item",
            )

        try:
            payer_wallet_address = canonicalize_ton_address(
                payer_wallet
            )
            public_payer_wallet = to_friendly_ton_address(
                payer_wallet_address, bounceable=False
            )
        except ValueError as exc:
            raise HubShopUseCaseError(
                status_code=400, detail="INVALID_PAYER_WALLET"
            ) from exc

        # NFT delivery is the owner's established recipient wallet, not
        # the external payer. EFHC packages credit the owner ID.
        item_type = str(getattr(item, "type", "UNKNOWN"))
        delivery_wallet_address = None
        public_delivery_wallet = None
        if item_type.startswith("NFT_VIP"):
            if expected_delivery_wallet is None:
                raise HubShopUseCaseError(
                    status_code=409, detail="DELIVERY_WALLET_MISMATCH"
                )
            try:
                delivery_wallet_address = (
                    await verified_vip_delivery_wallet(
                        db, global_id=_global_id_db(global_id),
                        selected_wallet=expected_delivery_wallet,
                    )
                )
                public_delivery_wallet = to_friendly_ton_address(
                    delivery_wallet_address, bounceable=False
                )
            except ValueError as exc:
                raise HubShopUseCaseError(
                    status_code=409, detail="DELIVERY_WALLET_MISMATCH"
                ) from exc
        elif expected_delivery_wallet is not None:
            raise HubShopUseCaseError(
                status_code=400, detail="DELIVERY_WALLET_NOT_APPLICABLE"
            )

        try:
            out = await svc.create_external_order_in_transaction(
                _global_id_db(global_id),
                order_payload,
                client_nonce,
                payer_wallet_address=payer_wallet_address,
                delivery_wallet_address=delivery_wallet_address,
            )
        except IdempotencyPayloadConflictError as exc:
            raise HubShopUseCaseError(
                status_code=409,
                detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
            ) from exc
        except ValueError as exc:
            detail = str(exc)
            conflict = detail in {
                "VIP_NUMBER_RESERVED",
                "VIP_NUMBER_ALREADY_SOLD",
                "VIP_NUMBER_NOT_AVAILABLE",
            }
            raise HubShopUseCaseError(
                status_code=(409 if conflict else 400),
                detail=detail,
            ) from exc

        pay = getattr(out, "pay", None) or (
            out.get("pay") if isinstance(out, dict) else None
        )
        order = getattr(out, "order", None) or (
            out.get("order") if isinstance(out, dict) else None
        )
        if not pay or not order:
            raise HubShopUseCaseError(
                status_code=500,
                detail="External order payload is incomplete",
            )
        asset = str(pay.get("method") or pay_method).upper()
        external_amount_atomic = str(
            pay.get("external_amount_atomic") or ""
        ).strip()
        external_decimals = int(pay.get("external_decimals") or 0)
        if not external_amount_atomic or external_decimals <= 0:
            raise HubShopUseCaseError(
                status_code=500,
                detail="External atomic payment snapshot is missing",
            )
        to_addr = str(pay.get("to_wallet") or "").strip()
        efhc_amount_d8 = (
            str(order.get("quantity_efhc") or "0")
            if item_type == "EFHC_PACKAGE"
            else "0"
        )
        try:
            intent = await create_intent_shop_external_in_transaction(
                db,
                global_id=global_id,
                idempotency_key=client_nonce,
                asset=asset,
                external_amount_atomic=external_amount_atomic,
                to_address=to_addr,
                efhc_amount_d8=efhc_amount_d8,
            )
        except ShopPreparationActiveError as exc:
            raise HubShopUseCaseError(
                status_code=409, detail=str(exc)
            ) from exc
        except IdempotencyPayloadConflictError as exc:
            raise HubShopUseCaseError(
                status_code=409,
                detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
            ) from exc
        except ValueError as exc:
            if str(exc) == "PENDING_INTENT_LIMIT_REACHED":
                raise HubShopUseCaseError(
                    status_code=409,
                    detail=(
                        'Active intent already exists; resume the '
                        'current payment path'
                    ),
                ) from exc
            raise

        order_id = int(order.get("id") or 0)
        if order_id <= 0:
            raise HubShopUseCaseError(
                status_code=500,
                detail="External order id is missing",
            )
        reservation = await bind_vip_number_reservation_in_transaction(
            db,
            item_code=sku,
            global_id=_global_id_db(global_id),
            idempotency_key=client_nonce,
            order_id=order_id,
            intent_id=int(intent["intent_id"]),
            expires_at=intent["confirmation_expires_at"],
        )
        await bind_order_intent_snapshot(
            db,
            params={
                "m": str(intent["payload"]),
                "iid": int(intent["intent_id"]),
                "global_id": global_id,
                "payer_wallet_address": payer_wallet_address,
                "delivery_wallet_address": delivery_wallet_address,
                "vip_number_reserved": (
                    str(reservation["number"]) if reservation else None
                ),
                "updated_at": utcnow(),
                "oid": order_id,
            },
        )
        await db.commit()

    return BrowserShopCreateIntentOut(
        global_id=global_id,
        intent_id=int(intent["intent_id"]),
        order_id=order_id,
        item_type=item_type,
        pay_method=asset,
        amount=str(intent["external_amount_display"]),
        external_amount_atomic=str(intent["external_amount_atomic"]),
        external_decimals=int(intent["external_decimals"]),
        external_amount_display=str(intent["external_amount_display"]),
        memo=str(intent["payload"]),
        to_wallet=to_addr,
        payer_wallet=public_payer_wallet,
        delivery_wallet=public_delivery_wallet,
        tonconnect_tx=intent.get("tonconnect_tx"),
        tonconnect_transport_kind=intent.get(
            "tonconnect_transport_kind"
        ),
        jetton_master_address=intent.get("jetton_master_address"),
        jetton_decimals=intent.get("jetton_decimals"),
        forward_payload_text=intent.get("forward_payload_text"),
        fee_message_ton_amount=intent.get("fee_message_ton_amount"),
        forward_ton_amount=intent.get("forward_ton_amount"),
        recipient_strategy=intent.get("recipient_strategy"),
        usdt_checkout_mode=intent.get("usdt_checkout_mode"),
        expires_at=intent["expires_at"],
    )


async def recover_unpaid_shop_intent(
    db: AsyncSession,
    *,
    global_id: str,
    intent_id: int,
    wallet_outcome: Literal["client_not_dispatched", "user_rejected"],
) -> bool:
    (
        'Recover only the exact unpaid intent; caller owns the '
        'transaction.\n'
        '\n'
        '    A wallet outcome is a client observation, not proof of '
        'chain absence.\n'
        '    Preserve any observed incoming transaction and the '
        'original memo/history;\n'
        '    late incoming transfers remain in the existing TON inbox '
        'reconciliation.\n'
        '    '
    )
    if wallet_outcome not in {"client_not_dispatched", "user_rejected"}:
        return False
    owner = _global_id_db(global_id)
    params = {
        "iid": intent_id,
        "owner": owner,
        "iid_text": str(intent_id),
    }
    intent = (
        (await shop_write_crud.lock_shop_abort_intent(db, params))
        .mappings()
        .one_or_none()
    )
    if not intent or intent["external_tx_hash"]:
        return False
    params.update(
        {
            "memo": str(intent["payload"]),
            "key": str(intent["idempotency_key"]),
            "issued_at": intent["created_at"],
        }
    )
    order = (
        (await shop_write_crud.lock_shop_abort_order(db, params))
        .mappings()
        .one_or_none()
    )
    if not order or order["tx_hash"] or order["paid_at"]:
        return False
    extra = order["extra"] or {}
    if intent["status"] == order["status"] == "CANCELED" and extra.get(
        "wallet_abort"
    ):
        return True
    if intent["status"] != "PENDING" or order["status"] != "PENDING":
        return False
    candidates = await shop_write_crud.read_shop_abort_inbox_candidates(
        db, params
    )
    for observed in candidates.scalars():
        parsed = parse_intent_payload(str(observed or ""))
        if parsed and parsed["payload"] == params["memo"]:
            return False
    params.update({"oid": int(order["id"]), "outcome": wallet_outcome})
    await shop_write_crud.cancel_unpaid_shop_intent(db, params)
    if extra.get("vip_number_reserved"):
        await shop_write_crud.release_exact_shop_vip_reservation(
            db,
            {
                **params,
                "sku": str(extra.get("sku") or ""),
                "owner_wire": global_id,
                "oid_text": str(order["id"]),
            },
        )
    return True
