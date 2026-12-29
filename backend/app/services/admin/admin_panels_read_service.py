from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.utils_core import format_decimal_str
from app.crud.admin import admin_panels_read_crud as crud
from app.deps import d8
from app.lib.time import utcnow
from app.models.panels_models import Panel
from app.services.admin.admin_panel_origin import load_admin_panel_origins, panel_lifecycle_eligible
from app.schemas.admin.admin_panels_api_schemas import (
    PanelItem,
    PanelsOut,
)
from app.utils.cursor_codec import encode_cursor
from sqlalchemy.ext.asyncio import AsyncSession


def _iso(dt: Any) -> str | None:
    if dt is None:
        return None
    if isinstance(dt, str):
        return dt
    if isinstance(dt, datetime):
        return dt.isoformat()
    return str(dt)


def _panel_item(panel: Panel, *, admin_origin: bool) -> PanelItem:
    meta = dict(panel.meta or {})
    is_dead = meta.get("protectively_voided") is True
    now = utcnow() if panel.expires_at is not None else None
    remaining_seconds = (
        max(0, int((panel.expires_at - now).total_seconds()))
        if (
            panel.is_active
            and panel.expires_at is not None
            and now is not None
        )
        else 0
    )
    return PanelItem(
        id=int(panel.id),
        public_id=panel.public_id,
        global_id=f"{int(panel.global_id):010d}",
        is_active=bool(panel.is_active),
        created_at=_iso(panel.created_at) or "",
        activated_at=_iso(panel.activated_at),
        expires_at=_iso(panel.expires_at),
        archived_at=_iso(panel.archived_at),
        last_generated_at=_iso(panel.last_generated_at),
        base_gen_per_sec=format_decimal_str(
            d8(panel.base_gen_per_sec or 0)
        ),
        generated_kwh=format_decimal_str(d8(panel.generated_kwh or 0)),
        protectively_voided=is_dead,
        protectively_voided_at=_iso(meta.get("protectively_voided_at")) if is_dead else None,
        protective_lifecycle_allowed=admin_origin and panel_lifecycle_eligible(panel, activate=is_dead),
        remaining_seconds=remaining_seconds,
    )


async def list_panels(db: AsyncSession, *, global_id: str | None, is_active: bool, limit: int, before_id: int | None, dead_only: bool = False) -> PanelsOut:
    rows = await crud.list_panels(db, global_id=global_id, is_active=is_active, limit=limit, before_id=before_id, dead_only=dead_only)
    next_cursor: str | None = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": int(rows[-1].id)})

    admin_origins = await load_admin_panel_origins(db, list(rows))
    return PanelsOut(
        ok=True,
        items=[
            _panel_item(panel, admin_origin=int(panel.id) in admin_origins)
            for panel in rows
        ],
        next_cursor=next_cursor,
    )


async def get_panel_by_public_id(db: AsyncSession, *, panel_id: str) -> PanelItem | None:
    panel = await crud.find_by_public_id(db, panel_id=panel_id)
    if panel is None:
        return None
    admin_origins = await load_admin_panel_origins(db, [panel])
    return _panel_item(panel, admin_origin=int(panel.id) in admin_origins)


async def get_panel_by_internal_id(db: AsyncSession, *, panel_id: int) -> PanelItem | None:
    panel = await crud.find_by_internal_id(db, panel_id=panel_id)
    if panel is None:
        return None
    admin_origins = await load_admin_panel_origins(db, [panel])
    return _panel_item(panel, admin_origin=int(panel.id) in admin_origins)
