from __future__ import annotations

from typing import Any

from app.services.admin.admin_notifications import AdminNotifier
from app.services.admin.admin_panel_protective_service import (
    PanelProtectiveError,
)
from app.services.admin.admin_panels_service import (
    AdminPanelsService,
    FreePanelActivationForbidden,
    PanelNotFound,
)
from sqlalchemy.ext.asyncio import AsyncSession


class PanelWriteError(Exception):
    def __init__(self, *, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


async def activate_panel(
    db: AsyncSession,
    *,
    panel_id: int,
    admin: Any,
    idem: str,
    reason: str | None = None,
) -> None:
    try:
        result = await AdminPanelsService.set_panel_active(
            db,
            panel_id=panel_id,
            activate=True,
            admin=admin,
            idempotency_key=idem,
            reason=reason,
        )
        if result.replay:
            await db.rollback()
        else:
            await db.commit()
    except FreePanelActivationForbidden as exc:
        await db.rollback()
        raise PanelWriteError(
            status_code=409,
            detail="ADMIN_FREE_PANEL_ACTIVATION_FORBIDDEN",
        ) from exc
    except PanelNotFound as exc:
        await db.rollback()
        raise PanelWriteError(
            status_code=404,
            detail="ADMIN_PANEL_NOT_FOUND",
        ) from exc
    except PanelProtectiveError as exc:
        await db.rollback()
        raise PanelWriteError(
            status_code=exc.status_code,
            detail=exc.code,
        ) from exc
    except Exception:
        await db.rollback()
        raise

    if (
        not result.replay
        and result.notification_id
        and result.notification_event
        and result.notification_message
    ):
        await AdminNotifier.send_telegram_after_commit(
            notification_id=result.notification_id,
            event=result.notification_event,
            message=result.notification_message,
        )
    return None


async def deactivate_panel(
    db: AsyncSession,
    *,
    panel_id: int,
    admin: Any,
    idem: str,
    reason: str | None = None,
) -> None:
    try:
        result = await AdminPanelsService.set_panel_active(
            db,
            panel_id=panel_id,
            activate=False,
            admin=admin,
            idempotency_key=idem,
            reason=reason,
        )
        if result.replay:
            await db.rollback()
        else:
            await db.commit()
    except PanelNotFound as exc:
        await db.rollback()
        raise PanelWriteError(
            status_code=404,
            detail="ADMIN_PANEL_NOT_FOUND",
        ) from exc
    except PanelProtectiveError as exc:
        await db.rollback()
        raise PanelWriteError(
            status_code=exc.status_code,
            detail=exc.code,
        ) from exc
    except Exception:
        await db.rollback()
        raise

    if (
        not result.replay
        and result.notification_id
        and result.notification_event
        and result.notification_message
    ):
        await AdminNotifier.send_telegram_after_commit(
            notification_id=result.notification_id,
            event=result.notification_event,
            message=result.notification_message,
        )
    return None
