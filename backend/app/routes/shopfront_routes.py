from __future__ import annotations

import re
from hashlib import sha256
from typing import Annotated
from urllib.parse import urlsplit

from app.core.database_core import new_session
from app.core.errors_core import EFHCError
from app.deps import (
    require_idempotency_key,
    require_idempotency_key_header_only,
)
from app.identity.financial_write_owner import (
    FinancialWriteOwnerError,
    resolve_and_lock_financial_write_owner,
)
from app.identity.telegram_channel import (
    TelegramChannelResolutionError,
    resolve_verified_telegram_subject,
)
from app.identity.shopfront_session import (
    ShopSessionError,
    exchange_shop_handoff,
    is_shop_session_claims,
)
from app.identity.types import (
    global_id_from_database,
    global_id_to_database,
    parse_global_id,
)
from app.lib.ton_address import canonicalize_ton_address
from app.routes.hub_shop_http_boundary import (
    _bot_open_url,
    _browser_shop_bootstrap,
    _browser_shop_catalog,
    _browser_shop_create_intent,
    _browser_shop_intent_status,
    _build_flow_truth,
    _decode_shop_operation,
    _get_active_intent_truth,
    _handoff_base_url,
    _resolve_handoff_owner,
    _telegram_sync_url,
    _wallet_sync_url,
    create_efhc_handoff_dependency,
)
from app.schemas.hub_schemas import (
    BrowserShopBootstrapOut,
    BrowserShopCatalogOut,
    BrowserShopCreateIntentIn,
    BrowserShopCreateIntentOut,
    BrowserShopProfileOut,
    HubEfhcHandoffOut,
    ShopfrontIntentAbortIn,
    ShopfrontIntentAbortOut,
    ShopfrontIntentSubmittedIn,
    ShopfrontIntentSubmittedOut,
    ShopfrontPrimaryWalletIn,
    ShopfrontSessionOut,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.schemas.outcome_schemas import (
    OutcomeCommentSchema,
    OutcomePromoSchema,
    WithdrawOutcomeBundleSchema,
)
from app.schemas.payment_intents_schemas import PaymentIntentStatusOut
from app.schemas.shop_schemas import (
    ShopOrderViewOut,
    ShopPurchaseByEFHCIn,
    ShopPurchaseByEFHCOut,
)
from app.schemas.wallet_schemas import (
    ShopWalletConnectIn,
    WalletConnectOut,
    WalletItemOut,
    WalletTonProofPayloadOut,
)
from app.services import tonconnect_proof_service, wallets_service
from app.services.hub_shop_write_service import (
    recover_unpaid_shop_intent,
)
from app.services.outcome_service import (
    get_withdraw_outcome_bundle,
)
from app.services.payment_intents_service import (
    get_intent_status_for_user,
    list_recent_intents_for_user,
)
from app.services.shop_prepayment_store import (
    ShopPreparationActiveError,
)
from app.services.shop_service import ShopFacade, list_orders_for_owner
from app.services.shop_submission_service import (
    ShopSubmissionNotFound,
    check_shop_submission,
)
from app.services.shopfront_profile_service import (
    get_latest_withdraw,
    read_shop_profile_account,
)
from app.services.transactions_service import (
    IdempotencyPayloadConflictError,
)
from app.standards.finance_rules import InsufficientEfhcFunds
from fastapi import APIRouter, Depends, HTTPException, Request, status

from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/shopfront", tags=["shopfront"])


def _handoff_token_from_request(
    request: Request,
    query_token: str | None,
) -> str | None:
    """Разрешить current handoff header и legacy query token.

    Новые frontend requests используют X-EFHC-Handoff. Query token
    сохраняется только для уже выданных старых ссылок.
    """

    raw = str(request.headers.get("X-EFHC-Handoff") or "").strip()
    if raw:
        return raw
    token = str(query_token or "").strip()
    return token or None


@router.get(
    "/profile",
    response_model=BrowserShopProfileOut,
    summary="Get external web profile by signed access key",
)
async def shopfront_profile(
    request: Request,
    token: str | None = None,
) -> BrowserShopProfileOut:
    handoff_token = _handoff_token_from_request(request, token)
    if not handoff_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Browser-shop linking is required",
        )
    claims = _decode_shop_operation(
        handoff_token,
        origin=request.headers.get("origin"),
        allow_scope=bool(request.headers.get("X-EFHC-Handoff")),
    )
    async with new_session() as db:
        global_id = await _resolve_handoff_owner(db, claims)
        account = await read_shop_profile_account(
            db, global_id=global_id
        )
        wallets = await wallets_service.list_wallets(
            db, global_id=global_id
        )
        orders = await list_orders_for_owner(
            db,
            global_id=global_id_to_database(parse_global_id(global_id)),
            limit=200,
            paid_only=True,
            include_submitted=True,
        )
        active_intent = await _get_active_intent_truth(
            db=db,
            global_id=global_id,
        )
        intent_history_rows = await list_recent_intents_for_user(
            db,
            global_id=global_id,
            limit=10,
        )
        active_payment = None
        latest_withdraw_request_id = None
        latest_withdraw_status = None
        latest_withdraw_outcome = None
        if active_intent is not None:
            row = await get_intent_status_for_user(
                db,
                global_id=global_id,
                intent_id=int(active_intent.intent_id),
            )
            if row.get("ok"):
                active_payment = PaymentIntentStatusOut(**row)
        latest_withdraw = await get_latest_withdraw(
            db, global_id=global_id
        )
        if latest_withdraw:
            latest_withdraw_request_id = int(latest_withdraw[0])
            latest_withdraw_status = str(latest_withdraw[1])
            bundle = await get_withdraw_outcome_bundle(
                db,
                request_id=latest_withdraw_request_id,
                global_id=global_id_to_database(
                    global_id_from_database(latest_withdraw[2])
                ),
            )
            latest_withdraw_outcome = WithdrawOutcomeBundleSchema(
                request_id=bundle.request_id,
                global_id=str(
                    global_id_from_database(bundle.global_id)
                ),
                outcome_kind=bundle.outcome_kind,
                locale=bundle.locale,
                comment=OutcomeCommentSchema.model_validate(
                    bundle.comment, from_attributes=True
                ),
                promo=(
                    OutcomePromoSchema.model_validate(
                        bundle.promo, from_attributes=True
                    )
                    if bundle.promo is not None
                    else None
                ),
                top_zone_enabled=bundle.top_zone_enabled,
                metadata=bundle.metadata,
            )

    wallet_items = [
        WalletItemOut.model_validate(wallet, from_attributes=True)
        for wallet in wallets
    ]
    intent_history = [
        PaymentIntentStatusOut(**row) for row in intent_history_rows
    ]
    order_items = [
        ShopOrderViewOut.model_validate(
            dict(
                id=int(o.id),
                type=str(o.order_type or "EFHC_PACKAGE"),
                sku=str(o.sku or "UNKNOWN"),
                quantity=1,
                status=str(o.status),
                global_id=str(global_id_from_database(o.global_id)),
                tx_hash=o.tx_hash,
                payment_method=o.payment_method,
                expected_amount=o.expected_amount,
                paid_at=o.paid_at,
                debited_bonus_efhc=None,
                debited__main__efhc=None,
                idempotency_key=o.idempotency_key,
                created_at=o.created_at,
                updated_at=o.updated_at or o.created_at,
            )
        )
        for o in orders
    ]
    wallet_linked = any(
        bool(getattr(wallet, "is_active", False)) for wallet in wallets
    )
    flow_truth = _build_flow_truth(
        handoff_configured=bool(_handoff_base_url()),
        wallet_linked=wallet_linked,
        wallet_sync_required=not wallet_linked,
        active_intent=active_intent,
        require_handoff=False,
    )
    return BrowserShopProfileOut(
        global_id=global_id,
        username=account["username"],
        main_balance=account["main_balance"],
        bonus_balance=account["bonus_balance"],
        wallets=wallet_items,
        orders=order_items,
        bot_open_url=_bot_open_url(),
        wallet_sync_url=_wallet_sync_url(),
        telegram_sync_url=_telegram_sync_url(),
        flow_truth=flow_truth,
        active_payment=active_payment,
        intent_history=intent_history,
        latest_withdraw_request_id=latest_withdraw_request_id,
        latest_withdraw_status=latest_withdraw_status,
        latest_withdraw_outcome=latest_withdraw_outcome,
    )


@router.post(
    "/access-key",
    response_model=HubEfhcHandoffOut,
    summary="Create signed access URL for external shopfront",
)
async def shopfront_access_key(
    out: Annotated[
        HubEfhcHandoffOut,
        Depends(create_efhc_handoff_dependency),
    ],
) -> HubEfhcHandoffOut:
    return out


@router.post(
    "/session/exchange",
    response_model=ShopfrontSessionOut,
    summary=(
        'Exchange one-time signed HUB handoff for scoped Shop session'
    ),
)
async def shopfront_session_exchange(
    request: Request,
) -> ShopfrontSessionOut:
    try:
        result = await exchange_shop_handoff(
            str(request.headers.get("X-EFHC-Handoff") or "").strip(),
            request.headers.get("origin"),
        )
        return ShopfrontSessionOut.model_validate(result)
    except ShopSessionError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


def _shop_wallet_scope(
    request: Request,
) -> tuple[dict, str | None, str]:
    credential = str(
        request.headers.get("X-EFHC-Handoff") or ""
    ).strip()
    claims = _decode_shop_operation(
        credential,
        origin=request.headers.get("origin"),
        allow_scope=True,
        require_origin=True,
    )
    if not is_shop_session_claims(claims):
        raise HTTPException(
            status_code=401, detail="SHOP_SESSION_INVALID"
        )
    host = urlsplit(str(claims["shop_origin"])).hostname
    return claims, host, sha256(credential.encode()).hexdigest()


async def _shop_wallet_telegram(
    db: AsyncSession, owner: str
) -> int:
    try:
        subject = await resolve_verified_telegram_subject(
            db, global_id=global_id_to_database(parse_global_id(owner))
        )
    except TelegramChannelResolutionError as exc:
        raise HTTPException(
            status_code=409,
            detail="SHOP_WALLET_TELEGRAM_MAPPING_REQUIRED",
        ) from exc
    if subject is None:
        raise HTTPException(
            status_code=409,
            detail="SHOP_WALLET_TELEGRAM_MAPPING_REQUIRED",
        )
    return subject


@router.post(
    "/wallet-proof",
    response_model=WalletTonProofPayloadOut,
    summary="Issue owner-scoped TonConnect wallet proof",
)
async def shopfront_wallet_proof(
    request: Request,
) -> WalletTonProofPayloadOut:
    claims, host, digest = _shop_wallet_scope(request)
    async with new_session() as db:
        owner = await _resolve_handoff_owner(db, claims)
        subject = await _shop_wallet_telegram(db, owner)
    out = tonconnect_proof_service.issue_payload(
        tg_id=subject, host=host, shop_scope=digest
    )
    return WalletTonProofPayloadOut(
        ton_proof_payload=out.payload,
        payload_token=out.payload_token,
        expires_at=out.expires_at,
        domain=out.domain,
    )


@router.post(
    "/wallet-bind",
    response_model=WalletConnectOut,
    summary="Bind a proved wallet within the signed Shop owner",
)
async def shopfront_wallet_bind(
    request: Request,
    payload: ShopWalletConnectIn,
    idempotency_key: Annotated[
        str, Depends(require_idempotency_key_header_only)
    ],
) -> WalletConnectOut:
    claims, host, digest = _shop_wallet_scope(request)
    async with new_session() as db:
        owner = await _resolve_handoff_owner(db, claims)
        subject = await _shop_wallet_telegram(db, owner)
        try:
            verified = await tonconnect_proof_service.check_proof(
                tg_id=subject,
                host=host,
                address=payload.address,
                payload_token=payload.payload_token,
                proof=payload.proof.model_dump(),
                public_key=payload.public_key,
                network=payload.network,
                shop_scope=digest,
            )
            if not (
                verified.accepted
                and verified.cryptographically_verified
            ):
                raise tonconnect_proof_service.TonProofInvalid(
                    "TONCONNECT_PROOF_REQUIRED"
                )
            current = await _resolve_handoff_owner(db, claims)
            locked = await resolve_and_lock_financial_write_owner(
                db,
                global_id=global_id_to_database(
                    parse_global_id(current)
                ),
            )
            if owner != current or locked.provider_tg_id != subject:
                raise HTTPException(
                    status_code=409,
                    detail="SHOP_WALLET_TELEGRAM_MAPPING_REQUIRED",
                )
            result = await wallets_service.connect_wallet(
                db,
                global_id=current,
                provider_tg_id=subject,
                address=payload.address,
                wallet_app=payload.wallet_app,
                idempotency_key=idempotency_key,
                verified_proof_payload_token=payload.payload_token,
                verified_proof_source=verified.reason,
            )
            if canonicalize_ton_address(
                result["wallet_address"]
            ) != canonicalize_ton_address(payload.address):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD"
                    ),
                )
            return WalletConnectOut(**result)
        except (
            tonconnect_proof_service.TonProofError,
            wallets_service.InvalidWalletAddress,
            wallets_service.WalletProofRequired,
        ) as exc:
            raise HTTPException(
                status_code=400, detail="SHOP_WALLET_PROOF_INVALID"
            ) from exc
        except (
            wallets_service.WalletConflict,
            wallets_service.WalletProofReplay,
            FinancialWriteOwnerError,
        ) as exc:
            raise HTTPException(
                status_code=409, detail="SHOP_WALLET_BINDING_CONFLICT"
            ) from exc


@router.post(
    "/primary-wallet",
    status_code=status.HTTP_204_NO_CONTENT,
    summary=(
        'Select an existing verified wallet within scoped Shop session'
    ),
)
async def shopfront_primary_wallet(
    request: Request, payload: ShopfrontPrimaryWalletIn
) -> None:
    credential = str(
        request.headers.get("X-EFHC-Handoff") or ""
    ).strip()
    claims = _decode_shop_operation(
        credential,
        origin=request.headers.get("origin"),
        allow_scope=True,
        require_origin=True,
    )
    if not is_shop_session_claims(claims):
        raise HTTPException(
            status_code=401, detail="SHOP_SESSION_INVALID"
        )
    async with new_session() as db:
        owner = await _resolve_handoff_owner(db, claims)
        wallets = await wallets_service.list_wallets(
            db, global_id=owner
        )
        wallet = next(
            (
                row
                for row in wallets
                if str(row.id) == str(payload.wallet_id)
                and row.is_active
                and row.proof_verified
            ),
            None,
        )
        if wallet is None:
            raise HTTPException(
                status_code=409, detail="SHOP_VERIFIED_WALLET_NOT_FOUND"
            )
        if wallet.is_primary:
            return
        try:
            await wallets_service.make_primary(
                db, global_id=owner, wallet_id=int(payload.wallet_id)
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=409, detail="SHOP_VERIFIED_WALLET_NOT_FOUND"
            ) from exc


@router.post(
    "/purchase-efhc",
    response_model=ShopPurchaseByEFHCOut,
    summary=(
        'Purchase a canonical VIP NFT with EFHC using scoped Shop '
        'session'
    ),
)
async def shopfront_purchase_efhc(
    request: Request,
    payload: ShopPurchaseByEFHCIn,
    idempotency_key: Annotated[str, Depends(require_idempotency_key)],
) -> ShopPurchaseByEFHCOut:
    claims = _decode_shop_operation(
        str(request.headers.get("X-EFHC-Handoff") or "").strip(),
        origin=request.headers.get("origin"),
        allow_scope=True,
        require_origin=True,
    )
    if not is_shop_session_claims(claims):
        raise HTTPException(
            status_code=401, detail="SHOP_SESSION_INVALID"
        )
    if payload.quantity != 1 or not (
        payload.sku in {"EFHC_VIP_NFT_ANY", "EFHC_VIP_NFT"}
        or re.fullmatch(
            r"EFHC_VIP_NFT(?:_ANY)?_NUMBER_(?!0000)[0-9]{4}",
            payload.sku,
        )
    ):
        raise HTTPException(
            status_code=400, detail="SHOP_VIP_SKU_REQUIRED"
        )
    async with new_session() as db:
        owner = await _resolve_handoff_owner(db, claims)
        try:
            out = await ShopFacade(db).purchase_by_efhc(
                int(owner), payload, idempotency_key
            )
        except InsufficientEfhcFunds as exc:
            # The canonical debit has not been applied and the order
            # transaction
            # has rolled back. This exact rejection permits a new Shop
            # attempt.
            raise EFHCError(
                code="insufficient_efhc_balance",
                message="Insufficient EFHC balance.",
                http_status=status.HTTP_422_UNPROCESSABLE_CONTENT,
            ) from exc
        except ShopPreparationActiveError as exc:
            raise HTTPException(
                status_code=409, detail=str(exc)
            ) from exc
        except IdempotencyPayloadConflictError as exc:
            raise HTTPException(
                status_code=409,
                detail="IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_PAYLOAD",
            ) from exc
        except ValueError as exc:
            if str(exc) in {
                "SHOP_VERIFIED_WALLET_NOT_FOUND",
                "DELIVERY_WALLET_NOT_APPLICABLE",
            }:
                raise HTTPException(
                    status_code=409, detail=str(exc)
                ) from exc
            raise
    return ShopPurchaseByEFHCOut(**out.model_dump())


@router.get(
    "/bootstrap",
    response_model=BrowserShopBootstrapOut,
    summary="Get shopfront bootstrap state",
)
async def shopfront_bootstrap(
    request: Request,
    token: str | None = None,
) -> BrowserShopBootstrapOut:
    handoff_token = _handoff_token_from_request(request, token)
    return await _browser_shop_bootstrap(
        token=handoff_token,
        origin=request.headers.get("origin"),
        allow_scope=bool(request.headers.get("X-EFHC-Handoff")),
    )


@router.get(
    "/catalog",
    response_model=BrowserShopCatalogOut,
    summary="Get shopfront catalog",
)
async def shopfront_catalog(request: Request) -> BrowserShopCatalogOut:
    # Catalog is public; an optional Shop scope must still be current.
    credential = str(
        request.headers.get("X-EFHC-Handoff") or ""
    ).strip()
    if credential:
        claims = _decode_shop_operation(
            credential,
            origin=request.headers.get("origin"),
            allow_scope=True,
        )
        if is_shop_session_claims(claims):
            async with new_session() as db:
                await _resolve_handoff_owner(db, claims)
    return await _browser_shop_catalog()


@router.post(
    "/create-intent",
    response_model=BrowserShopCreateIntentOut,
    summary="Create external shopfront intent",
)
async def shopfront_create_intent(
    request: Request,
    payload: BrowserShopCreateIntentIn,
) -> BrowserShopCreateIntentOut:
    header = request.headers.get("X-EFHC-Handoff")
    return await _browser_shop_create_intent(
        payload=payload,
        origin=request.headers.get("origin"),
        credential_header=header,
        allow_scope=bool(header),
    )


@router.get(
    "/intent-status",
    response_model=PaymentIntentStatusOut,
    summary="Get external shopfront intent status",
)
async def shopfront_intent_status(
    request: Request,
    intent_id: ApiLifetimeId,
    token: str | None = None,
) -> PaymentIntentStatusOut:
    handoff_token = _handoff_token_from_request(request, token)
    if not handoff_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Browser-shop linking is required",
        )
    return await _browser_shop_intent_status(
        token=handoff_token,
        intent_id=int(intent_id),
        origin=request.headers.get("origin"),
        allow_scope=bool(request.headers.get("X-EFHC-Handoff")),
    )


@router.post(
    "/intent-abort",
    response_model=ShopfrontIntentAbortOut,
    summary=(
        'Recover an exact unpaid Shop intent after known wallet '
        'non-dispatch'
    ),
)
async def shopfront_intent_abort(
    request: Request,
    payload: ShopfrontIntentAbortIn,
    idempotency_key: Annotated[str, Depends(require_idempotency_key)],
) -> ShopfrontIntentAbortOut:
    credential = str(
        request.headers.get("X-EFHC-Handoff") or ""
    ).strip()
    claims = _decode_shop_operation(
        credential,
        origin=request.headers.get("origin"),
        allow_scope=True,
        require_origin=True,
    )
    async with new_session() as db:
        owner = await _resolve_handoff_owner(db, claims)
        recovered = await recover_unpaid_shop_intent(
            db,
            global_id=owner,
            intent_id=int(payload.intent_id),
            wallet_outcome=payload.wallet_outcome,
        )
        if not recovered:
            raise HTTPException(
                status_code=409, detail="SHOP_INTENT_NOT_RECOVERABLE"
            )
        await db.commit()
    return ShopfrontIntentAbortOut(intent_id=payload.intent_id)

@router.post(
    "/intent-submitted",
    response_model=ShopfrontIntentSubmittedOut,
    summary="Verify an owned Shop payment after wallet submission",
)
async def shopfront_intent_submitted(
    request: Request,
    payload: ShopfrontIntentSubmittedIn,
    idempotency_key: Annotated[
        str, Depends(require_idempotency_key_header_only)
    ],
) -> ShopfrontIntentSubmittedOut:
    credential = str(
        request.headers.get("X-EFHC-Handoff") or ""
    ).strip()
    claims = _decode_shop_operation(
        credential,
        origin=request.headers.get("origin"),
        allow_scope=True,
        require_origin=True,
    )
    async with new_session() as db:
        owner = await _resolve_handoff_owner(db, claims)
    try:
        state = await check_shop_submission(
            global_id=owner, intent_id=int(payload.intent_id)
        )
    except ShopSubmissionNotFound as exc:
        raise HTTPException(
            status_code=404, detail="Payment intent not found"
        ) from exc
    return ShopfrontIntentSubmittedOut(
        intent_id=payload.intent_id, state=state
    )
