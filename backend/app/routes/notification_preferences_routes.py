"""Authenticated preference update; no GET polling."""

from __future__ import annotations

from typing import Annotated

from app.deps import get_db
from app.identity.auth_context import AuthContext
from app.identity.auth_dependencies import require_auth_context
from app.identity.auth_provider import AuthProvider
from app.identity.types import global_id_to_database
from app.schemas.notification_preferences_schemas import (
    NotificationPreferences,
    NotificationPreferenceUpdate,
)
from app.services.notification_preferences_service import (
    NotificationOwnerUnavailable,
    NotificationPreferenceConflict,
    update_notification_preferences,
)
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(
    prefix="/profile/notifications",
    tags=["profile-notifications"],
)


@router.patch("", response_model=NotificationPreferences)
async def patch_notification_preferences(
    payload: NotificationPreferenceUpdate,
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> NotificationPreferences:
    if (
        context.provider
        not in {AuthProvider.TELEGRAM, AuthProvider.TON}
        or not context.session_id
    ):
        raise HTTPException(
            status_code=403, detail="VERIFIED_ACCOUNT_REQUIRED"
        )
    try:
        async with db.begin():
            result = await update_notification_preferences(
                db,
                global_id=global_id_to_database(context.global_id),
                update=payload,
            )
    except NotificationPreferenceConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "NOTIFICATION_PREFERENCE_REVISION_CONFLICT",
                "current": exc.current.model_dump(mode="json"),
            },
        ) from exc
    except NotificationOwnerUnavailable as exc:
        raise HTTPException(
            status_code=403, detail="VERIFIED_ACCOUNT_REQUIRED"
        ) from exc
    response.headers["Cache-Control"] = "no-store"
    return result
