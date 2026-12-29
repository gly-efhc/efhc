from __future__ import annotations

from urllib.parse import urlsplit

from app.crud.profile_photo_sources_crud import (
    read_verified_photo_identities,
)
from app.schemas.auth_session_api_schemas import (
    ProfilePhotoSourceResponse,
    ProfilePhotoSourcesResponse,
)
from sqlalchemy.ext.asyncio import AsyncSession


def _safe_avatar_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or len(candidate) > 2048:
        return None
    if any(ord(ch) < 32 for ch in candidate):
        return None
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    return candidate


async def get_photo_sources(
    db: AsyncSession, *, global_id: int
) -> ProfilePhotoSourcesResponse:
    rows = await read_verified_photo_identities(db, global_id=global_id)
    by_provider: dict[str, ProfilePhotoSourceResponse] = {}
    for identity in rows:
        metadata = identity.provider_metadata
        if not isinstance(metadata, dict):
            continue
        avatar_url = _safe_avatar_url(
            metadata.get("avatar_url") or metadata.get("photo_url")
        )
        provider = str(identity.provider or "").strip()
        if not avatar_url or not provider or provider in by_provider:
            continue
        by_provider[provider] = ProfilePhotoSourceResponse(
            provider=provider,
            avatar_url=avatar_url,
            is_primary=bool(identity.is_primary),
        )

    return ProfilePhotoSourcesResponse(
        items=tuple(by_provider.values())
    )
