(
    'Global ID owned avatar preference: no binaries, no server image '
    'fetching.\n'
    '\n'
    'The preference is a namespaced, revisioned value of the existing '
    'users.meta\n'
    'JSONB column. This keeps the frozen 0001 PostgreSQL schema '
    'unchanged.\n'
)

from __future__ import annotations

from typing import Annotated

from app.deps import get_db
from app.identity.auth_context import AuthContext
from app.identity.auth_dependencies import require_auth_context
from app.identity.types import global_id_to_database
from app.schemas.profile_avatar_api_schemas import (
    AvatarEnvelope,
    AvatarSources,
    AvatarUpdate,
    ProfileUsernameOut,
    ProfileUsernameUpdate,
)
from app.services.profile_avatar_service import (
    AvatarUseCaseError,
    read_avatar,
    read_avatar_sources,
    update_avatar,
)
from app.services.user_profile_service import (
    ProfileUsernameError,
    read_profile_name_details,
    read_profile_username,
    update_profile_name_parts,
    update_profile_username,
)
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/profile/avatar", tags=["profile-avatar"])


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


def _avatar_for_client(
    result: AvatarEnvelope,
    include_crop: bool,
    include_saved_url: bool = False,
) -> AvatarEnvelope:
    # Older strict clients (including crop-aware ones) must not receive
    # new fields.
    data = result.model_dump(mode="json", exclude_unset=True)
    if not include_crop:
        data["preference"]["selection"].pop("crop", None)
    if not include_saved_url:
        data.pop("savedUrl", None)
    return AvatarEnvelope.model_validate(data)


@router.get(
    "", response_model=AvatarEnvelope, response_model_exclude_unset=True
)
async def get_avatar(
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
    include_crop: bool = False,
    include_saved_url: bool = False,
) -> AvatarEnvelope:
    owner = global_id_to_database(context.global_id)
    try:
        result = await read_avatar(db, owner=owner)
    except AvatarUseCaseError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc
    _no_store(response)
    return _avatar_for_client(result, include_crop, include_saved_url)


@router.get("/sources", response_model=AvatarSources)
async def get_avatar_sources(
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AvatarSources:
    owner = global_id_to_database(context.global_id)
    result = await read_avatar_sources(db, owner=owner)
    _no_store(response)
    return result


@router.put(
    "", response_model=AvatarEnvelope, response_model_exclude_unset=True
)
async def put_avatar(
    payload: AvatarUpdate,
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
    include_crop: bool = False,
    include_saved_url: bool = False,
    remove_saved_url: bool = False,
) -> AvatarEnvelope:
    owner = global_id_to_database(context.global_id)
    try:
        result = await update_avatar(
            db,
            owner=owner,
            payload=payload,
            retain_saved_url=include_saved_url,
            remove_saved_url=remove_saved_url,
        )
    except AvatarUseCaseError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail
        ) from exc
    _no_store(response)
    return _avatar_for_client(result, include_crop, include_saved_url)


@router.get("/username", response_model=ProfileUsernameOut)
async def get_profile_username(
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
    include_fields: bool = False,
) -> ProfileUsernameOut:
    owner = global_id_to_database(context.global_id)
    try:
        if include_fields:
            details = await read_profile_name_details(
                db, global_id=owner
            )
        else:
            details = {
                "username": await read_profile_username(
                    db, global_id=owner
                )
            }
    except ProfileUsernameError as exc:
        raise HTTPException(status_code=404, detail=exc.code) from exc
    _no_store(response)
    return ProfileUsernameOut(
        global_id=context.global_id.display, **details
    )


@router.put("/username", response_model=ProfileUsernameOut)
async def put_profile_username(
    payload: ProfileUsernameUpdate,
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ProfileUsernameOut:
    owner = global_id_to_database(context.global_id)
    try:
        if payload.first_name is not None:
            details = await update_profile_name_parts(
                db,
                global_id=owner,
                first_name=payload.first_name,
                last_name=payload.last_name or "",
            )
        else:
            assert payload.username is not None
            details = {
                "username": await update_profile_username(
                    db, global_id=owner, username=payload.username
                )
            }
    except ProfileUsernameError as exc:
        code = 404 if exc.code == "profile_unavailable" else 422
        raise HTTPException(status_code=code, detail=exc.code) from exc
    _no_store(response)
    return ProfileUsernameOut(
        global_id=context.global_id.display, **details
    )
