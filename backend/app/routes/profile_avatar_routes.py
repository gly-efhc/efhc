"""Global ID owned avatar preference: no binaries, no server image fetching.

The preference is a namespaced, revisioned value of the existing users.meta
JSONB column. This keeps the frozen 0001 PostgreSQL schema unchanged.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from app.deps import get_db
from app.identity.auth_context import AuthContext
from app.identity.auth_dependencies import require_auth_context
from app.identity.types import global_id_to_database
from fastapi import APIRouter, Depends, HTTPException, Response
from app.schemas.profile_avatar_api_schemas import (
    StrictModel,
    ProviderChoice,
    UrlChoice,
    IconChoice,
    SystemChoice,
    AvatarPreference,
    AvatarUpdate,
    AvatarEnvelope,
    AvatarSource,
    AvatarSources,
    AvatarIcon,
    Selection,
    validate_https_avatar_url,
)
from app.services.profile_avatar_service import AvatarUseCaseError, read_avatar, read_avatar_sources, update_avatar, META_KEY
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/profile/avatar", tags=["profile-avatar"])
def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


@router.get("", response_model=AvatarEnvelope)
async def get_avatar(
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: AsyncSession = Depends(get_db),
) -> AvatarEnvelope:
    owner = global_id_to_database(context.global_id)
    try:
        result = await read_avatar(db, owner=owner)
    except AvatarUseCaseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    _no_store(response)
    return result


@router.get("/sources", response_model=AvatarSources)
async def get_avatar_sources(
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: AsyncSession = Depends(get_db),
) -> AvatarSources:
    owner = global_id_to_database(context.global_id)
    result = await read_avatar_sources(db, owner=owner)
    _no_store(response)
    return result


@router.put("", response_model=AvatarEnvelope)
async def put_avatar(
    payload: AvatarUpdate,
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: AsyncSession = Depends(get_db),
) -> AvatarEnvelope:
    owner = global_id_to_database(context.global_id)
    try:
        result = await update_avatar(db, owner=owner, payload=payload)
    except AvatarUseCaseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    _no_store(response)
    return result
