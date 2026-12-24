from __future__ import annotations

import os
from datetime import timedelta
from typing import cast
from urllib.parse import (
    parse_qsl,
    urlencode,
    urlsplit,
    urlunsplit,
)
from uuid import uuid4

from app.core.config_core import get_settings
from app.core.database_core import new_session
from app.core.security_core import create_jwt_token, decode_jwt_token
from app.deps import get_db
from app.identity.financial_owner import FinancialReadOwner
from app.identity.auth_context import AuthContext
from app.identity.auth_dependencies import require_auth_context
from app.identity.financial_read_dependency import (
    get_financial_read_owner,
)
from app.identity.types import (
    global_id_from_database,
    global_id_to_database,
    parse_global_id,
)
from app.lib.time import utcnow
from app.schemas.hub_schemas import (
    BrowserShopActiveIntentOut,
    BrowserShopBootstrapOut,
    BrowserShopCatalogItemOut,
    BrowserShopCatalogOut,
    BrowserShopCreateIntentIn,
    BrowserShopCreateIntentOut,
    BrowserShopFlowTruthOut,
    HubEfhcHandoffOut,
    HubLinkOut,
    HubShopTruthOut,
    HubSupportLinkOut,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.schemas.payment_intents_schemas import PaymentIntentStatusOut
from app.schemas.shop_schemas import ShopOrderExternalIn
from app.schemas.wallet_schemas import WalletItemOut
from app.services import wallets_service
from app.services.admin.admin_hub_links_service import admin_list_hub_links
from app.services.hub_support_service import list_active_support_links
from app.services.hub_shop_read_service import get_active_intent_truth as _get_active_intent_truth
from app.services.hub_shop_write_service import HubShopUseCaseError, create_browser_shop_order, resolve_handoff_owner
from app.services.payment_intents_service import (
    _wallet_readiness_payload,
    get_intent_status_for_user,
    get_usdt_checkout_mode,
)
from app.services.shop_service import (
    ShopFacade,
)
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes.hub_shop_http_boundary import (
    _global_id_db,
    _owner_global_id,
    _handoff_base_url,
    _resolve_handoff_owner,
    _build_flow_truth,
    _append_token,
    _bot_open_url,
    _telegram_sync_url,
    _wallet_sync_url,
    _browser_shop_bootstrap,
    _browser_shop_catalog,
    _browser_shop_create_intent,
    _browser_shop_intent_status,
    create_efhc_handoff_dependency,
)

router = APIRouter(prefix="/hub", tags=["hub"])


_ACTIVE_INTENT_STATUSES = ("PENDING", "SENT")


@router.get("/links", response_model=list[HubLinkOut])
async def hub_links(
    db: AsyncSession = Depends(get_db),
) -> list[HubLinkOut]:
    """Public read-only projection of active non-support Hub links."""
    rows = await admin_list_hub_links(db, active_only=True)
    return [HubLinkOut.model_validate(row) for row in rows]


@router.get("/support-links", response_model=list[HubSupportLinkOut])
async def hub_support_links(
    db: AsyncSession = Depends(get_db),
) -> list[HubSupportLinkOut]:
    rows = await list_active_support_links(db)
    return [HubSupportLinkOut.model_validate(row) for row in rows]





























@router.post(
    "/efhc-handoff",
    response_model=HubEfhcHandoffOut,
    summary="Create signed Hub EFHC handoff URL",
)
async def create_efhc_handoff(
    owner: FinancialReadOwner = Depends(get_financial_read_owner),
    context: AuthContext = Depends(require_auth_context),
) -> HubEfhcHandoffOut:
    return await create_efhc_handoff_dependency(owner=owner, context=context)


@router.get(
    "/shop-truth",
    response_model=HubShopTruthOut,
    summary="Get Hub → browser-shop truth-layer state",
)
async def get_hub_shop_truth(
    owner: FinancialReadOwner = Depends(get_financial_read_owner),
) -> HubShopTruthOut:
    async with new_session() as db:
        wallets = await wallets_service.list_wallets(
            db,
            global_id=_owner_global_id(owner),
        )
        active_intent = await _get_active_intent_truth(
            db=db,
            global_id=_owner_global_id(owner),
        )

    active_wallet = next(
        (w for w in wallets if bool(getattr(w, "is_active", False))),
        None,
    )
    active_addr = (
        str(getattr(active_wallet, "wallet_address", ""))
        if active_wallet is not None
        else None
    )
    wallet_linked = active_wallet is not None
    flow_truth = _build_flow_truth(
        handoff_configured=bool(_handoff_base_url()),
        wallet_linked=wallet_linked,
        wallet_sync_required=not wallet_linked,
        active_intent=active_intent,
        require_handoff=False,
    )
    return HubShopTruthOut(
        handoff_configured=flow_truth.handoff_configured,
        handoff_mode=flow_truth.handoff_mode,
        wallet_linked=wallet_linked,
        wallet_sync_required=not wallet_linked,
        active_wallet_address=active_addr,
        bot_open_url=_bot_open_url(),
        telegram_sync_url=_telegram_sync_url(),
        wallet_sync_url=_wallet_sync_url(),
        flow_truth=flow_truth,
    )


@router.get(
    "/browser-shop-bootstrap",
    response_model=BrowserShopBootstrapOut,
    summary="Get browser-shop bootstrap state",
    include_in_schema=False,
)
async def get_browser_shop_bootstrap(
    token: str | None = None,
) -> BrowserShopBootstrapOut:
    """Compatibility alias к canonical shopfront bootstrap helper."""
    return await _browser_shop_bootstrap(token=token)





@router.get(
    "/browser-shop-catalog",
    response_model=BrowserShopCatalogOut,
    summary="Get browser-shop storefront cards",
    include_in_schema=False,
)
async def get_browser_shop_catalog() -> BrowserShopCatalogOut:
    """Compatibility alias к canonical shopfront catalog helper."""
    return await _browser_shop_catalog()





@router.post(
    "/browser-shop-create-intent",
    response_model=BrowserShopCreateIntentOut,
    summary="Create browser-shop external intent",
    include_in_schema=False,
)
async def create_browser_shop_intent(
    payload: BrowserShopCreateIntentIn,
) -> BrowserShopCreateIntentOut:
    """Compatibility alias к canonical shopfront create-intent helper."""
    return await _browser_shop_create_intent(payload)





@router.get(
    "/browser-shop-intent-status",
    response_model=PaymentIntentStatusOut,
    summary="Get browser-shop intent status",
    include_in_schema=False,
)
async def get_browser_shop_intent_status(
    token: str,
    intent_id: ApiLifetimeId,
) -> PaymentIntentStatusOut:
    """Compatibility alias к canonical shopfront intent-status helper."""
    return await _browser_shop_intent_status(token=token, intent_id=intent_id)
