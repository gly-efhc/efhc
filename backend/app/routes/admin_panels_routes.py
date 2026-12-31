"""Read-only Admin panel lookup; purchases remain user-owned."""

from __future__ import annotations

from typing import Annotated, Any

from app.deps import decode_cursor_or_400, get_db, require_admin
from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.admin.admin_panels_api_schemas import (
    PanelItem,
    PanelsOut,
)
from app.schemas.panel_public_id import is_valid_panel_public_id
from app.services.admin.admin_panels_read_service import (
    get_panel_by_internal_id,
    get_panel_by_public_id,
    list_panels,
)
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/admin/panels", tags=["admin:panels"])


# Keep the canonical API and allow the RELEASE proxy's normalized path.
@router.get(
    "",
    response_model=PanelsOut,
    include_in_schema=False,
)
@router.get("/", response_model=PanelsOut)
async def admin_panels_list(
    global_id: Annotated[ApiExternalGlobalId | None, Query()] = None,
    is_active: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
    *,
    ctx: Annotated[Any, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PanelsOut:
    before_id = None
    if cursor:
        payload = decode_cursor_or_400(cursor)
        cursor_id = payload.get("id")
        if cursor_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="ADMIN_PANELS_CURSOR_INVALID",
            )
        before_id = int(cursor_id)
    return await list_panels(
        db,
        global_id=global_id,
        is_active=is_active,
        limit=limit,
        before_id=before_id,
    )


@router.get("/{panel_id}", response_model=PanelItem)
async def admin_panel_get(
    panel_id: str,
    ctx: Annotated[Any, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PanelItem:
    # A PNL is public and immutable; numeric internal IDs remain
    # technical
    # compatibility input only, never a replacement for a public PNL.
    if is_valid_panel_public_id(panel_id):
        panel = await get_panel_by_public_id(db, panel_id=panel_id)
    elif panel_id.isascii() and panel_id.isdigit():
        panel = await get_panel_by_internal_id(
            db, panel_id=int(panel_id)
        )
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
