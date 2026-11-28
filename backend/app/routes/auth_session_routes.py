"""Provider-neutral session endpoints цикла 1618."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import urlsplit

from app.deps import get_db
from app.identity.auth_context import AuthContext, AuthContextResponse
from app.identity.auth_dependencies import (
    get_auth_session_service,
    require_auth_context,
    require_auth_session_token,
)
from app.identity.auth_runtime_services import AuthSessionService
from app.identity.types import global_id_to_database
from app.identity.user_identities_storage_contract import (
    UserIdentityStatus,
)
from app.services.profile_photo_sources_service import get_photo_sources, _safe_avatar_url
from fastapi import APIRouter, Depends, HTTPException, Response, status
from app.schemas.auth_session_api_schemas import (
    ProfilePhotoSourceResponse,
    ProfilePhotoSourcesResponse,
)
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/auth", tags=["auth"])





@router.get(
    "/session",
    response_model=AuthContextResponse,
    summary="Получить текущий provider-neutral auth context",
)
async def get_current_auth_session(
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
) -> AuthContextResponse:
    """Вернуть безопасный context без token и provider subject."""

    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return AuthContextResponse.from_auth_context(context)


@router.get(
    "/profile-photos",
    response_model=ProfilePhotoSourcesResponse,
    summary="Получить доступные фотографии из подтверждённых провайдеров аккаунта",
)
async def get_profile_photo_sources(
    response: Response,
    context: Annotated[AuthContext, Depends(require_auth_context)],
    db: AsyncSession = Depends(get_db),
) -> ProfilePhotoSourcesResponse:
    """Вернуть только безопасные avatar URL из verified связанных identities.

    Provider subjects, auth tokens и полные provider metadata наружу не выдаются.
    """

    result = await get_photo_sources(db, global_id=global_id_to_database(context.global_id))

    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return result


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Отозвать текущую server-side auth session",
)
async def logout_auth_session(
    token: Annotated[str, Depends(require_auth_session_token)],
    service: Annotated[
        AuthSessionService,
        Depends(get_auth_session_service),
    ],
) -> Response:
    """Атомарно отозвать bearer token без его логирования."""

    if not await service.revoke(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Auth session недействительна",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return Response(
        status_code=status.HTTP_204_NO_CONTENT,
        headers={
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
        },
    )


__all__ = [
    "get_current_auth_session",
    "get_profile_photo_sources",
    "logout_auth_session",
    "router",
]
