"""Display-only rank avatar projection, batched per returned page."""
from __future__ import annotations

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models.user_models import User
from app.models.identity_models import UserIdentity
from app.schemas.ranks_schemas import RankAvatarOut
from app.services.profile_avatar_service import META_KEY, _read_saved, _identity_image, AVAILABLE_SYSTEM_AVATARS


def display_rank_avatar(meta: dict | None, identities: list[UserIdentity]) -> RankAvatarOut:
    saved = _read_saved((meta or {}).get(META_KEY))
    if saved is None:
        return RankAvatarOut()
    selected = saved.preference.selection
    if selected.kind == "system" and selected.systemId in AVAILABLE_SYSTEM_AVATARS:
        return RankAvatarOut(system_id=selected.systemId)
    if selected.kind == "url":
        return RankAvatarOut(kind="photo", src=selected.url, crop=selected.crop)
    if selected.kind == "provider":
        identity = next((item for item in identities if str(item.id) == selected.identityId), None)
        src = _identity_image(identity) if identity is not None else None
        if src:
            return RankAvatarOut(kind="photo", src=src, crop=selected.crop)
    return RankAvatarOut()


async def read_rank_avatars(db: AsyncSession, global_ids: list[int]) -> dict[int, RankAvatarOut]:
    ids = sorted(set(global_ids))
    if not ids:
        return {}
    # Only the visible page. One bounded query, no per-row API or database requests.
    result = await db.execute(
        select(User.global_id, User.meta, UserIdentity)
        .outerjoin(UserIdentity, and_(
            UserIdentity.global_id == User.global_id,
            UserIdentity.is_verified.is_(True),
            UserIdentity.status == "active",
        ))
        .where(User.global_id.in_(ids))
    )
    grouped: dict[int, tuple[dict | None, list[UserIdentity]]] = {}
    for global_id, meta, identity in result.all():
        entry = grouped.setdefault(int(global_id), (meta, []))
        if identity is not None:
            entry[1].append(identity)
    return {gid: display_rank_avatar(meta, identities) for gid, (meta, identities) in grouped.items()}
