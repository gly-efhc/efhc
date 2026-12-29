from __future__ import annotations

from app.core.logging_core import get_logger
from app.schemas.hub_admin_schemas import (
    HubLinkAdminCreateIn,
    HubLinkAdminOut,
    HubLinkAdminReorderIn,
    HubLinkAdminToggleIn,
    HubLinkAdminUpdateIn,
    HubSupportLinkAdminCreateIn,
    HubSupportLinkAdminUpdateIn,
)
from app.services.admin.admin_hub_links_service import (
    HubLinkAdminError,
    admin_create_hub_link,
    admin_create_support_link,
    admin_delete_hub_link,
    admin_reorder_hub_links,
    admin_reorder_support_links,
    admin_toggle_hub_link,
    admin_toggle_support_link,
    admin_update_hub_link,
    admin_update_support_link,
)
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)


class AdminHubWriteError(Exception):
    def __init__(self, *, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def admin_hub_link_create_operation(
    db: AsyncSession, *, payload: HubLinkAdminCreateIn
) -> HubLinkAdminOut:
    try:
        row = await admin_create_hub_link(
            db,
            code=payload.code,
            title=payload.title,
            subtitle=payload.subtitle,
            url=payload.url,
            target_kind=payload.target_kind,
            open_mode=payload.open_mode,
            sort_order=payload.sort_order,
            is_active=payload.is_active,
            icon_key=payload.icon_key,
        )
        await db.commit()
        return HubLinkAdminOut.model_validate(row)
    except HubLinkAdminError as exc:
        await db.rollback()
        raise AdminHubWriteError(
            status_code=400, detail=str(exc)
        ) from exc
    except Exception:
        await db.rollback()
        logger.exception("admin hub create failed")
        raise AdminHubWriteError(
            status_code=500,
            detail="ADMIN_HUB_CREATE_UNAVAILABLE",
        ) from None


async def admin_hub_link_update_operation(
    db: AsyncSession, *, link_id: int, payload: HubLinkAdminUpdateIn
) -> HubLinkAdminOut:
    try:
        row = await admin_update_hub_link(
            db,
            link_id=link_id,
            title=payload.title,
            subtitle=payload.subtitle,
            url=payload.url,
            target_kind=payload.target_kind,
            open_mode=payload.open_mode,
            sort_order=payload.sort_order,
            is_active=payload.is_active,
            icon_key=payload.icon_key,
        )
        await db.commit()
        return HubLinkAdminOut.model_validate(row)
    except HubLinkAdminError as exc:
        await db.rollback()
        raise AdminHubWriteError(
            status_code=404, detail=str(exc)
        ) from exc
    except Exception:
        await db.rollback()
        logger.exception("admin hub update failed")
        raise AdminHubWriteError(
            status_code=500,
            detail="ADMIN_HUB_UPDATE_UNAVAILABLE",
        ) from None


async def admin_hub_link_toggle_operation(
    db: AsyncSession, *, link_id: int, payload: HubLinkAdminToggleIn
) -> HubLinkAdminOut:
    try:
        row = await admin_toggle_hub_link(
            db,
            link_id=link_id,
            is_active=payload.is_active,
        )
        await db.commit()
        return HubLinkAdminOut.model_validate(row)
    except HubLinkAdminError as exc:
        await db.rollback()
        raise AdminHubWriteError(
            status_code=404, detail=str(exc)
        ) from exc
    except Exception:
        await db.rollback()
        logger.exception("admin hub toggle failed")
        raise AdminHubWriteError(
            status_code=500,
            detail="ADMIN_HUB_TOGGLE_UNAVAILABLE",
        ) from None


async def admin_hub_links_reorder_operation(
    db: AsyncSession, *, payload: HubLinkAdminReorderIn
) -> list[HubLinkAdminOut]:
    try:
        row_items = [item.model_dump() for item in payload.items]
        rows = await admin_reorder_hub_links(db, items=row_items)
        await db.commit()
        return [HubLinkAdminOut.model_validate(row) for row in rows]
    except HubLinkAdminError as exc:
        await db.rollback()
        raise AdminHubWriteError(
            status_code=404, detail=str(exc)
        ) from exc
    except Exception:
        await db.rollback()
        logger.exception("admin hub reorder failed")
        raise AdminHubWriteError(
            status_code=500,
            detail="ADMIN_HUB_REORDER_UNAVAILABLE",
        ) from None


async def admin_support_link_create_operation(
    db: AsyncSession, *, payload: HubSupportLinkAdminCreateIn
) -> HubLinkAdminOut:
    try:
        row = await admin_create_support_link(
            db,
            code=payload.code,
            title=payload.title,
            subtitle=payload.subtitle,
            url=payload.url,
            sort_order=payload.sort_order,
            is_active=payload.is_active,
            icon_key=payload.icon_key,
        )
        await db.commit()
        return HubLinkAdminOut.model_validate(row)
    except HubLinkAdminError as exc:
        await db.rollback()
        raise AdminHubWriteError(
            status_code=400, detail=str(exc)
        ) from exc
    except Exception:
        await db.rollback()
        logger.exception("admin support link create failed")
        raise AdminHubWriteError(
            status_code=500,
            detail="ADMIN_SUPPORT_LINK_CREATE_UNAVAILABLE",
        ) from None


async def admin_support_link_update_operation(
    db: AsyncSession,
    *,
    link_id: int,
    payload: HubSupportLinkAdminUpdateIn,
) -> HubLinkAdminOut:
    try:
        row = await admin_update_support_link(
            db,
            link_id=link_id,
            title=payload.title,
            subtitle=payload.subtitle,
            url=payload.url,
            sort_order=payload.sort_order,
            is_active=payload.is_active,
            icon_key=payload.icon_key,
        )
        await db.commit()
        return HubLinkAdminOut.model_validate(row)
    except HubLinkAdminError as exc:
        await db.rollback()
        raise AdminHubWriteError(
            status_code=404, detail=str(exc)
        ) from exc
    except Exception:
        await db.rollback()
        logger.exception("admin support link update failed")
        raise AdminHubWriteError(
            status_code=500,
            detail="ADMIN_SUPPORT_LINK_UPDATE_UNAVAILABLE",
        ) from None


async def admin_support_link_toggle_operation(
    db: AsyncSession, *, link_id: int, payload: HubLinkAdminToggleIn
) -> HubLinkAdminOut:
    try:
        row = await admin_toggle_support_link(
            db, link_id=link_id, is_active=payload.is_active
        )
        await db.commit()
        return HubLinkAdminOut.model_validate(row)
    except HubLinkAdminError as exc:
        await db.rollback()
        raise AdminHubWriteError(
            status_code=404, detail=str(exc)
        ) from exc
    except Exception:
        await db.rollback()
        logger.exception("admin support link toggle failed")
        raise AdminHubWriteError(
            status_code=500,
            detail="ADMIN_SUPPORT_LINK_TOGGLE_UNAVAILABLE",
        ) from None


async def admin_support_links_reorder_operation(
    db: AsyncSession, *, payload: HubLinkAdminReorderIn
) -> list[HubLinkAdminOut]:
    try:
        rows = await admin_reorder_support_links(
            db, items=[item.model_dump() for item in payload.items]
        )
        await db.commit()
        return [HubLinkAdminOut.model_validate(row) for row in rows]
    except HubLinkAdminError as exc:
        await db.rollback()
        raise AdminHubWriteError(
            status_code=404, detail=str(exc)
        ) from exc
    except Exception:
        await db.rollback()
        logger.exception("admin support links reorder failed")
        raise AdminHubWriteError(
            status_code=500,
            detail="ADMIN_SUPPORT_LINK_REORDER_UNAVAILABLE",
        ) from None


async def admin_hub_link_delete_operation(
    db: AsyncSession, *, link_id: int
) -> None:
    try:
        await admin_delete_hub_link(db, link_id=link_id)
        await db.commit()
    except HubLinkAdminError as exc:
        await db.rollback()
        raise AdminHubWriteError(
            status_code=409, detail="ADMIN_HUB_DELETE_PROTECTED"
        ) from exc
    except Exception:
        await db.rollback()
        logger.exception("admin hub delete failed")
        raise AdminHubWriteError(
            status_code=500,
            detail="ADMIN_HUB_DELETE_UNAVAILABLE",
        ) from None
