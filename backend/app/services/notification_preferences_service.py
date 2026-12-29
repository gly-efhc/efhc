"""One revisioned preference row per authenticated Global ID."""

from __future__ import annotations

from app.crud.identity_owner_crud import read_active_owner_global_id
from app.crud.notification_crud import (
    insert_notification_preference_if_absent,
    locked_preference,
    read_notification_language,
)
from app.models.notification_models import UserNotificationPreference
from app.schemas.notification_preferences_schemas import (
    NotificationPreferences,
    NotificationPreferenceUpdate,
)
from sqlalchemy.ext.asyncio import AsyncSession


class NotificationPreferenceConflict(Exception):
    def __init__(self, current: NotificationPreferences) -> None:
        super().__init__("NOTIFICATION_PREFERENCE_REVISION_CONFLICT")
        self.current = current


class NotificationOwnerUnavailable(Exception):
    pass


def _projection(
    row: UserNotificationPreference | None,
) -> NotificationPreferences:
    if row is None:
        return NotificationPreferences()
    return NotificationPreferences.model_validate(
        {
            "enabled": row.enabled,
            "language": row.language,
            "revision": row.revision,
        }
    )


async def update_notification_preferences(
    db: AsyncSession,
    *,
    global_id: int,
    update: NotificationPreferenceUpdate,
) -> NotificationPreferences:
    (
        'Caller owns transaction. Never create a preference for a '
        'guest.'
    )
    if await read_active_owner_global_id(db, gid=global_id) is None:
        raise NotificationOwnerUnavailable()

    row = await locked_preference(db, global_id)
    current = _projection(row)
    if current.revision != update.expected_revision:
        raise NotificationPreferenceConflict(current)
    enabled = (
        update.enabled
        if update.enabled is not None
        else current.enabled
    )
    language = (
        update.language
        if update.language is not None
        else current.language
    )
    if enabled == current.enabled and language == current.language:
        return current

    if row is None:
        inserted = await insert_notification_preference_if_absent(
            db,
            global_id=global_id,
            enabled=enabled,
            language=language,
        )
        if inserted is None:
            raise NotificationPreferenceConflict(
                _projection(await locked_preference(db, global_id))
            )
        return NotificationPreferences(
            enabled=enabled,
            language=language,
            revision=1,
        )

    row.enabled = enabled
    row.language = language
    row.revision += 1
    await db.flush()
    return _projection(row)


async def read_synced_notification_language(
    db: AsyncSession, *, global_id: int
) -> str | None:
    (
        'The same server-owned language selected in authenticated '
        'application settings.'
    )
    return await read_notification_language(db, global_id=global_id)
