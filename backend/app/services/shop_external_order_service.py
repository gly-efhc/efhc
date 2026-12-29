from __future__ import annotations

from decimal import Decimal

from app.contracts.shop_contract import ShopContract
from app.crud.hub_shop_write_crud import bind_order_intent_snapshot
from app.crud.shop_balance_read_crud import read_balances
from app.identity.types import global_id_to_database, parse_global_id
from app.lib.time import utcnow
from app.schemas.shop_schemas import (
    ShopOrderExternalIn,
    ShopOrderExternalOut,
)
from app.services import wallets_service
from app.services.payment_intents_service import (
    create_intent_shop_external_in_transaction,
)
from app.services.shop_prepayment_store import (
    ShopPreparationActiveError,
)
from app.services.shop_service import (
    bind_vip_number_reservation_in_transaction,
)
from app.services.transactions_service import (
    IdempotencyPayloadConflictError,
)
from sqlalchemy.ext.asyncio import AsyncSession


class ShopExternalError(Exception):
    def __init__(self, *, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def get_user_balances(
    db: AsyncSession, *, global_id: int
) -> tuple[Decimal, Decimal] | None:
    rec = await read_balances(db, global_id=global_id)
    return (Decimal(rec[0]), Decimal(rec[1])) if rec else None


async def create_external_order(
    db: AsyncSession,
    *,
    owner_global_id: str,
    payload: ShopOrderExternalIn,
    idempotency_key: str,
    svc: ShopContract,
) -> ShopOrderExternalOut:
    owner_global_id_db = global_id_to_database(
        parse_global_id(owner_global_id)
    )
    wallets = await wallets_service.list_wallets(
        db, global_id=owner_global_id
    )
    primary_wallet = next(
        (
            wallet
            for wallet in wallets
            if wallet.is_primary
            and wallet.is_active
            and wallet.proof_verified
        ),
        None,
    )
    if primary_wallet is None:
        raise ShopExternalError(
            status_code=409,
            detail=(
                'Verified primary wallet is required before external '
                'Shop payment'
            ),
        )
    payer_wallet_address = str(primary_wallet.wallet_address)
    # Канон: денежные POST — Idempotency-Key.
    client_nonce = str(idempotency_key)

    try:
        try:
            out = await svc.create_external_order_in_transaction(
                owner_global_id_db, payload, client_nonce
            )
        except IdempotencyPayloadConflictError as exc:
            raise ShopExternalError(
                status_code=409,
                detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
            ) from exc

        # Канон A+B: создаём PaymentIntent и возвращаем tx для
        # TonConnect.
        pay = getattr(out, "pay", None) or (
            out.get("pay") if isinstance(out, dict) else None
        )
        order = getattr(out, "order", None) or (
            out.get("order") if isinstance(out, dict) else None
        )
        if not pay or not order:
            raise ShopExternalError(
                status_code=500,
                detail="External order payload is incomplete.",
            )

        asset = str(pay.get("method") or "TON").upper()
        external_amount_atomic = str(
            pay.get("external_amount_atomic") or ""
        ).strip()
        external_decimals = int(pay.get("external_decimals") or 0)
        if not external_amount_atomic or external_decimals <= 0:
            raise ShopExternalError(
                status_code=500,
                detail="External atomic payment snapshot is missing",
            )
        to_addr = str(pay.get("to_wallet") or "").strip()
        order_type = str(
            order.get("type") or order.get("order_type") or ""
        )
        efhc_amount_d8 = (
            str(order.get("quantity_efhc") or "0")
            if order_type == "EFHC"
            else "0"
        )
        try:
            intent = await create_intent_shop_external_in_transaction(
                db,
                global_id=owner_global_id,
                idempotency_key=str(idempotency_key),
                asset=asset,
                external_amount_atomic=external_amount_atomic,
                to_address=to_addr,
                efhc_amount_d8=efhc_amount_d8,
            )
        except ShopPreparationActiveError as exc:
            raise ShopExternalError(
                status_code=409, detail=str(exc)
            ) from exc
        except IdempotencyPayloadConflictError as exc:
            raise ShopExternalError(
                status_code=409,
                detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
            ) from exc

        # Привязываем заказ к payload (для watcher match) без новых
        # полей.
        try:
            order_id = int(order.get("id") or 0)
        except Exception:
            order_id = 0
        if order_id <= 0:
            raise ShopExternalError(
                status_code=500,
                detail="External order id is missing.",
            )
        try:
            reservation = (
                await bind_vip_number_reservation_in_transaction(
                    db,
                    item_code=str(payload.sku),
                    global_id=owner_global_id_db,
                    idempotency_key=client_nonce,
                    order_id=order_id,
                    intent_id=int(intent["intent_id"]),
                    expires_at=intent["confirmation_expires_at"],
                )
            )
        except ValueError as exc:
            detail = str(exc)
            conflict = detail in {
                "VIP_NUMBER_RESERVED",
                "VIP_NUMBER_ALREADY_SOLD",
                "VIP_NUMBER_NOT_AVAILABLE",
            }
            raise ShopExternalError(
                status_code=(409 if conflict else 400),
                detail=detail,
            ) from exc
        delivery_wallet_address = (
            payer_wallet_address if order_type == "NFT" else None
        )

        await bind_order_intent_snapshot(
            db,
            params={
                "m": str(intent["payload"]),
                "iid": int(intent["intent_id"]),
                "global_id": owner_global_id,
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

        pay["memo"] = str(intent["payload"])
        pay["tonconnect_tx"] = intent["tonconnect_tx"]
        return ShopOrderExternalOut(order=order, pay=pay)
    except BaseException:
        await db.rollback()
        raise
