from __future__ import annotations

from typing import Any

from app.crud.hub_support_crud import list_active_links
from app.models.hub_links_models import HubLink
from sqlalchemy.ext.asyncio import AsyncSession

SUPPORT_LINK_CODE_PREFIX = "support_"


def _public_support_link(link: HubLink) -> dict[str, Any]:
    return {
        "id": int(link.id),
        "title": link.title,
        "subtitle": link.subtitle,
        "url": link.url,
        "open_mode": link.open_mode,
        "icon_key": link.icon_key,
    }


async def list_active_support_links(
    db: AsyncSession,
) -> list[dict[str, Any]]:
    rows = await list_active_links(
        db, code_prefix=SUPPORT_LINK_CODE_PREFIX
    )
    return [_public_support_link(row) for row in rows]
