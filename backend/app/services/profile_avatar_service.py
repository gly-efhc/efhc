from __future__ import annotations

from datetime import UTC, datetime

from app.crud import profile_avatar_crud as crud
from app.models.identity_models import UserIdentity
from app.models.user_models import User
from app.schemas.profile_avatar_api_schemas import (
    AvatarEnvelope,
    AvatarPreference,
    AvatarSource,
    AvatarSources,
    AvatarUpdate,
    Selection,
    SystemChoice,
    UrlChoice,
    validate_https_avatar_url,
)
from sqlalchemy.ext.asyncio import AsyncSession


class AvatarUseCaseError(Exception):
    def __init__(self, *, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


META_KEY = "avatar_preference_v1"
AVAILABLE_SYSTEM_AVATARS = frozenset({"avatar-01", "avatar-02"})


def _default_preference(
    identities: list[UserIdentity],
) -> AvatarPreference:
    # Default for uninitialized profiles; saved selections are
    # preserved.
    return AvatarPreference(
        schemaVersion=1,
        selection=SystemChoice(kind="system", systemId="avatar-01"),
        fallbackIcon="EI-07",
    )


def _identity_image(identity: UserIdentity) -> str | None:
    if identity.provider == "apple":
        return None
    metadata = identity.provider_metadata
    if not isinstance(metadata, dict):
        return None
    for key in ("avatar_url", "photo_url"):
        candidate = metadata.get(key)
        if not isinstance(candidate, str):
            continue
        try:
            return validate_https_avatar_url(candidate)
        except ValueError:
            continue
    return None


def _read_saved(value: object) -> AvatarEnvelope | None:
    if not isinstance(value, dict):
        return None
    try:
        # Retired EI images are gone; migrate only the icon field,
        # preserving
        # provider selection, revision, update timestamp and ownership.
        candidate = dict(value)
        preference = candidate.get("preference")
        if isinstance(preference, dict):
            candidate["preference"] = {
                **preference,
                "fallbackIcon": "EI-07",
            }
        return AvatarEnvelope.model_validate(candidate)
    except ValueError:
        # Corrupt legacy metadata must not become a forged image URL.
        return None


def _envelope(
    user: User, identities: list[UserIdentity]
) -> AvatarEnvelope:
    saved = _read_saved((user.meta or {}).get(META_KEY))
    return saved or AvatarEnvelope(
        preference=_default_preference(identities),
        revision=0,
        updatedAt=None,
    )


async def read_avatar(
    db: AsyncSession, *, owner: int
) -> AvatarEnvelope:
    user = await crud.get_user(db, owner=owner)
    if user is None:
        raise AvatarUseCaseError(
            status_code=404, detail="profile_unavailable"
        )
    result = _envelope(user, await crud.list_identities(db, owner))
    return result


async def read_avatar_sources(
    db: AsyncSession, *, owner: int
) -> AvatarSources:
    rows = await crud.list_identities(db, owner)
    items: list[AvatarSource] = []
    for identity in rows:
        src = _identity_image(identity)
        unsupported = identity.provider in {"apple", "ton"}
        items.append(
            AvatarSource(
                identityId=str(identity.id),
                provider=identity.provider,
                label=identity.provider,
                avatarUrl=src,
                status=(
                    "unsupported"
                    if unsupported
                    else "available"
                    if src
                    else "no_photo"
                ),
                photoRevision=str(identity.updated_at or "0"),
            )
        )
    return AvatarSources(items=items)


def _saved_url_after_update(
    previous: AvatarEnvelope,
    selected: Selection,
    *,
    retain_saved_url: bool,
    remove_saved_url: bool,
) -> UrlChoice | None:
    # Old strict clients keep their former active-URL removal semantics.
    if selected.kind == "url":
        return selected if retain_saved_url else None
    if remove_saved_url:
        return None
    if previous.preference.selection.kind == "url":
        return (
            previous.preference.selection if retain_saved_url else None
        )
    return previous.savedUrl


async def update_avatar(
    db: AsyncSession,
    *,
    owner: int,
    payload: AvatarUpdate,
    retain_saved_url: bool = False,
    remove_saved_url: bool = False,
) -> AvatarEnvelope:
    # Lock the owning row for the entire preference revision
    # transaction.
    user = await crud.get_user(db, owner=owner, lock=True)
    if user is None:
        raise AvatarUseCaseError(
            status_code=404, detail="profile_unavailable"
        )
    identities = await crud.list_identities(db, owner)
    previous = _envelope(user, identities)
    if previous.revision != payload.expectedRevision:
        raise AvatarUseCaseError(
            status_code=409, detail="avatar_revision_conflict"
        )
    selected = payload.preference.selection
    if selected.kind == "provider":
        # Guard the selected identity under a lock, not only from GET
        # cache.
        identity = await crud.lock_identity(
            db, owner=owner, identity_id=int(selected.identityId)
        )
        if identity is None:
            raise AvatarUseCaseError(
                status_code=422, detail="avatar_identity_unavailable"
            )
    if (
        selected.kind == "system"
        and selected.systemId not in AVAILABLE_SYSTEM_AVATARS
    ):
        raise AvatarUseCaseError(
            status_code=422, detail="avatar_system_unavailable"
        )
    saved_url = _saved_url_after_update(
        previous,
        selected,
        retain_saved_url=retain_saved_url,
        remove_saved_url=remove_saved_url,
    )
    result = AvatarEnvelope(
        preference=payload.preference,
        revision=previous.revision + 1,
        updatedAt=datetime.now(UTC).isoformat(),
        **({"savedUrl": saved_url} if saved_url is not None else {}),
    )
    crud.set_preference(
        user,
        key=META_KEY,
        value=result.model_dump(mode="json", exclude_unset=True),
    )
    await db.commit()
    return result
