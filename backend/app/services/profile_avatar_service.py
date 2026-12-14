from __future__ import annotations

from datetime import UTC, datetime
from app.crud import profile_avatar_crud as crud
from app.models.identity_models import UserIdentity
from app.models.user_models import User
from app.schemas.profile_avatar_api_schemas import AvatarPreference, AvatarEnvelope, AvatarUpdate, AvatarSource, AvatarSources, Selection, ProviderChoice, IconChoice, validate_https_avatar_url
from sqlalchemy.ext.asyncio import AsyncSession


class AvatarUseCaseError(Exception):
    def __init__(self, *, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


META_KEY = "avatar_preference_v1"
def _default_preference(identities: list[UserIdentity]) -> AvatarPreference:
    """Use verified Telegram photo only on first initialized preference."""
    verified_telegram = next(
        (item for item in identities
         if item.provider == "telegram"
         and item.status == "active" and item.is_verified
         and _identity_image(item)),
        None,
    )
    selection: Selection = (
        ProviderChoice(kind="provider", identityId=str(verified_telegram.id))
        if verified_telegram is not None else IconChoice(kind="icon")
    )
    return AvatarPreference(
        schemaVersion=1, selection=selection, fallbackIcon="EI-07"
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
        # Retired EI images are gone; migrate only the icon field, preserving
        # provider selection, revision, update timestamp and ownership.
        candidate = dict(value)
        preference = candidate.get("preference")
        if isinstance(preference, dict):
            candidate["preference"] = {**preference, "fallbackIcon": "EI-07"}
        return AvatarEnvelope.model_validate(candidate)
    except ValueError:
        # Corrupt legacy metadata must not become a forged image URL.
        return None


def _envelope(user: User, identities: list[UserIdentity]) -> AvatarEnvelope:
    saved = _read_saved((user.meta or {}).get(META_KEY))
    return saved or AvatarEnvelope(
        preference=_default_preference(identities), revision=0,
        updatedAt=None,
    )



async def read_avatar(db: AsyncSession, *, owner: int) -> AvatarEnvelope:
    user = await crud.get_user(db, owner=owner)
    if user is None:
        raise AvatarUseCaseError(status_code=404, detail="profile_unavailable")
    result = _envelope(user, await crud.list_identities(db, owner))
    return result


async def read_avatar_sources(db: AsyncSession, *, owner: int) -> AvatarSources:
    rows = await crud.list_identities(db, owner)
    items: list[AvatarSource] = []
    for identity in rows:
        src = _identity_image(identity)
        unsupported = identity.provider in {"apple", "ton"}
        items.append(AvatarSource(
            identityId=str(identity.id),
            provider=identity.provider,
            label=identity.provider,
            avatarUrl=src,
            status=("unsupported" if unsupported
                    else "available" if src else "no_photo"),
            photoRevision=str(identity.updated_at or "0"),
        ))
    return AvatarSources(items=items)


async def update_avatar(db: AsyncSession, *, owner: int, payload: AvatarUpdate) -> AvatarEnvelope:
    # Lock the owning row for the entire preference revision transaction.
    user = await crud.get_user(db, owner=owner, lock=True)
    if user is None:
        raise AvatarUseCaseError(status_code=404, detail="profile_unavailable")
    identities = await crud.list_identities(db, owner)
    previous = _envelope(user, identities)
    if previous.revision != payload.expectedRevision:
        raise AvatarUseCaseError(status_code=409, detail="avatar_revision_conflict")
    selected = payload.preference.selection
    if selected.kind == "provider":
        # Guard the selected identity under a lock, not only from GET cache.
        identity = await crud.lock_identity(db, owner=owner, identity_id=int(selected.identityId))
        if identity is None:
            raise AvatarUseCaseError(
                status_code=422, detail="avatar_identity_unavailable"
            )
    if selected.kind == "system":
        # All existing system slots are reserved/unavailable.
        raise AvatarUseCaseError(
            status_code=422, detail="avatar_system_unavailable"
        )
    result = AvatarEnvelope(
        preference=payload.preference, revision=previous.revision + 1,
        updatedAt=datetime.now(UTC).isoformat(),
    )
    crud.set_preference(user, key=META_KEY, value=result.model_dump(mode="json", exclude_unset=True))
    await db.commit()
    return result
