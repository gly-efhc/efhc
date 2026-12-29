# backend/app/routes/admin_panels_routes.py
# ======================================================================
# Админские HTTP-ручки «Панели» EFHC Bot.
#
# UI:
# - GET /admin/panels?global_id=...&is_active=true
# - PATCH /admin/panels/{panel_id}/activate
# - PATCH /admin/panels/{panel_id}/deactivate
#
# Канон:
# - require_admin
# - Idempotency-Key для изменений
# - логирование действия
# ======================================================================

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from app.deps import (
    decode_cursor_or_400,
    get_db,
    require_admin,
    require_admin_write,
)
from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.admin.admin_panels_api_schemas import (
    AdminPanelLifecycleIn,
    PanelItem,
    PanelsOut,
)
from app.schemas.id_schemas import ApiLifetimeId
from app.schemas.panel_public_id import (
    is_valid_panel_public_id,
)
from app.services.admin.admin_panels_read_service import (
    get_panel_by_internal_id,
    get_panel_by_public_id,
    list_panels,
)
from app.services.admin.admin_panels_write_service import (
    PanelWriteError,
    activate_panel,
    deactivate_panel,
)
from app.services.admin.admin_rbac import RBAC
from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/admin/panels", tags=["admin:panels"])


def _iso(dt: Any) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        return dt
    if isinstance(dt, datetime):
        return dt.isoformat()
    return str(dt)


def _require_idempotency(idem: str | None) -> str:
    k = (idem or "").strip()
    if not k:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header is required",
        )
    return k


@router.get("/", response_model=PanelsOut)
async def admin_panels_list(
    global_id: Annotated[ApiExternalGlobalId | None, Query()] = None,
    is_active: Annotated[bool, Query()] = False,
    dead_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    *,
    ctx: Annotated[Any, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PanelsOut:
    if dead_only and (global_id is None or is_active):
        raise HTTPException(status_code=400, detail="ADMIN_PANEL_DEAD_SEARCH_REQUIRES_OWNER")
    before_id = None
    if cursor:
        payload = decode_cursor_or_400(cursor)
        cursor_id = payload.get("id")
        if cursor_id is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ADMIN_PANELS_CURSOR_INVALID")
        before_id = int(cursor_id)
    return await list_panels(db, global_id=global_id, is_active=is_active, limit=limit, before_id=before_id, dead_only=dead_only)


@router.get("/{panel_id}", response_model=PanelItem)
async def admin_panel_get(
    panel_id: str,
    ctx: Annotated[Any, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PanelItem:
    # A PNL is public and immutable; numeric internal IDs remain technical
    # compatibility input only, never a replacement for a public PNL.
    if is_valid_panel_public_id(panel_id):
        panel = await get_panel_by_public_id(db, panel_id=panel_id)
    elif panel_id.isascii() and panel_id.isdigit():
        panel = await get_panel_by_internal_id(db, panel_id=int(panel_id))
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ADMIN_PANEL_IDENTIFIER_INVALID",
        )
    if panel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="ADMIN_PANEL_NOT_FOUND",
        )
    return panel


@router.patch("/{panel_id}/activate", status_code=204)
async def admin_panels_activate(
    panel_id: ApiLifetimeId,
    payload: AdminPanelLifecycleIn | None = None,
    idempotency_key: Annotated[
        str | None,
        Header(alias='Idempotency-Key'),
    ] = None,
    *,
    ctx: Annotated[Any, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    idem = _require_idempotency(idempotency_key)
    try:
        await activate_panel(db, panel_id=panel_id, admin=RBAC.admin_from_auth_context(ctx), idem=idem, reason=payload.reason if payload else None)
    except PanelWriteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return None


@router.patch("/{panel_id}/deactivate", status_code=204)
async def admin_panels_deactivate(
    panel_id: ApiLifetimeId,
    payload: AdminPanelLifecycleIn | None = None,
    idempotency_key: Annotated[
        str | None,
        Header(alias='Idempotency-Key'),
    ] = None,
    *,
    ctx: Annotated[Any, Depends(require_admin_write)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    idem = _require_idempotency(idempotency_key)
    try:
        await deactivate_panel(db, panel_id=panel_id, admin=RBAC.admin_from_auth_context(ctx), idem=idem, reason=payload.reason if payload else None)
    except PanelWriteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return None
