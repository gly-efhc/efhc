# backend/app/routes/admin_hub_routes.py
# ======================================================================
# EFHC Bot — Admin Hub links manager
# ----------------------------------------------------------------------
# Назначение:
# Канонический backend router для отдельного раздела Admin Hub.
#
# Канон текущего Admin Hub repair:
# • Admin Hub живёт по `/admin/hub/*`, не под `/admin/shop/*`.
# • Shop router и Hub router не вкладываются друг в друга.
# • Изменения Hub links доступны только через admin guard.
# • Runtime-код из Песочницы не переносится.
# ======================================================================

from __future__ import annotations

from typing import Annotated, Any

from app.core.logging_core import get_logger
from app.deps import get_db, require_admin, require_admin_write
from app.identity.shopfront_session import trusted_shop_url
from app.schemas.hub_admin_schemas import (
    HubLinkAdminCreateIn,
    HubLinkAdminOut,
    HubLinkAdminReorderIn,
    HubLinkAdminToggleIn,
    HubLinkAdminUpdateIn,
    HubSupportLinkAdminCreateIn,
    HubSupportLinkAdminUpdateIn,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.services.admin.admin_hub_links_service import (
    admin_list_hub_links,
    admin_list_support_links,
)
from app.services.admin.admin_hub_write_service import (
    AdminHubWriteError,
    admin_hub_link_create_operation,
    admin_hub_link_delete_operation,
    admin_hub_link_toggle_operation,
    admin_hub_link_update_operation,
    admin_hub_links_reorder_operation,
    admin_support_link_create_operation,
    admin_support_link_toggle_operation,
    admin_support_link_update_operation,
    admin_support_links_reorder_operation,
)
from app.services.hub_reserved_links import RESERVED_HUB_LINKS
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/admin/hub", tags=["admin:hub"])
logger = get_logger(__name__)


@router.get("/links", response_model=list[HubLinkAdminOut])
async def admin_hub_links_list(
    active_only: bool = False,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> list[HubLinkAdminOut]:
    rows = await admin_list_hub_links(db, active_only=active_only)
    # Keep the persisted backend handoff transport intact. Only this
    # Admin
    # read projection exposes the configured public Shop destination.
    return [
        HubLinkAdminOut.model_validate(
            {
                **row,
                "title": RESERVED_HUB_LINKS["efhc_buy"][0],
                "canonical_url": trusted_shop_url() or None,
            }
            if row["code"] == "efhc_buy"
            else row
        )
        for row in rows
    ]


@router.post("/links", response_model=HubLinkAdminOut)
async def admin_hub_link_create(
    payload: HubLinkAdminCreateIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> HubLinkAdminOut:
    try:
        return await admin_hub_link_create_operation(
            db, payload=payload
        )
    except AdminHubWriteError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.put("/links/{link_id}", response_model=HubLinkAdminOut)
async def admin_hub_link_update(
    link_id: ApiLifetimeId,
    payload: HubLinkAdminUpdateIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> HubLinkAdminOut:
    try:
        return await admin_hub_link_update_operation(
            db, link_id=link_id, payload=payload
        )
    except AdminHubWriteError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.post(
    "/links/{link_id}/toggle",
    response_model=HubLinkAdminOut,
)
async def admin_hub_link_toggle(
    link_id: ApiLifetimeId,
    payload: HubLinkAdminToggleIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> HubLinkAdminOut:
    try:
        return await admin_hub_link_toggle_operation(
            db, link_id=link_id, payload=payload
        )
    except AdminHubWriteError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.post("/links/reorder", response_model=list[HubLinkAdminOut])
async def admin_hub_links_reorder(
    payload: HubLinkAdminReorderIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> list[HubLinkAdminOut]:
    try:
        return await admin_hub_links_reorder_operation(
            db, payload=payload
        )
    except AdminHubWriteError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.get("/support-links", response_model=list[HubLinkAdminOut])
async def admin_support_links_list(
    active_only: bool = False,
    *,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin)],
) -> list[HubLinkAdminOut]:
    rows = await admin_list_support_links(db, active_only=active_only)
    return [HubLinkAdminOut.model_validate(row) for row in rows]


@router.post("/support-links", response_model=HubLinkAdminOut)
async def admin_support_link_create(
    payload: HubSupportLinkAdminCreateIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> HubLinkAdminOut:
    try:
        return await admin_support_link_create_operation(
            db, payload=payload
        )
    except AdminHubWriteError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.put(
    "/support-links/{link_id}",
    response_model=HubLinkAdminOut,
)
async def admin_support_link_update(
    link_id: ApiLifetimeId,
    payload: HubSupportLinkAdminUpdateIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> HubLinkAdminOut:
    try:
        return await admin_support_link_update_operation(
            db, link_id=link_id, payload=payload
        )
    except AdminHubWriteError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.post(
    "/support-links/{link_id}/toggle",
    response_model=HubLinkAdminOut,
)
async def admin_support_link_toggle(
    link_id: ApiLifetimeId,
    payload: HubLinkAdminToggleIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> HubLinkAdminOut:
    try:
        return await admin_support_link_toggle_operation(
            db, link_id=link_id, payload=payload
        )
    except AdminHubWriteError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.post(
    "/support-links/reorder", response_model=list[HubLinkAdminOut]
)
async def admin_support_links_reorder(
    payload: HubLinkAdminReorderIn,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> list[HubLinkAdminOut]:
    try:
        return await admin_support_links_reorder_operation(
            db, payload=payload
        )
    except AdminHubWriteError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc


@router.delete("/links/{link_id}", status_code=204)
async def admin_hub_link_delete(
    link_id: ApiLifetimeId,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[Any, Depends(require_admin_write)],
) -> None:
    try:
        await admin_hub_link_delete_operation(db, link_id=link_id)
    except AdminHubWriteError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc
