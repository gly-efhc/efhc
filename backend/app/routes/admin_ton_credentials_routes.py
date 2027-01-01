"""Dedicated OWNER-only TON credentials. No public secret read API."""
from __future__ import annotations

import json
from typing import Annotated

from app.core.ton_provider_credentials import TonCredentialError
from app.deps import (
    AuthContext, get_db, require_admin, require_admin_write,
)
from app.domain.ton_provider_schedule import Provider
from app.schemas.admin.admin_ton_credentials_schemas import (
    ProviderCredentialOut, TonCredentialsOut,
)
from app.services.admin import admin_ton_credentials_service as service
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(
    prefix="/admin/ton-credentials", tags=["admin:ton-credentials"]
)


@router.get("", response_model=TonCredentialsOut)
async def status(
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin)],
    check: bool = False,
) -> TonCredentialsOut:
    response.headers["Cache-Control"] = "private, no-store"
    return await service.read_status(db, check=check)


async def _read_key(request: Request) -> str:
    # FastAPI's default body validation may echo rejected input.
    # This small secret-specific parser emits only a constant error.
    content_type = request.headers.get("content-type", "")
    if content_type.split(";")[0].lower() != "application/json":
        raise HTTPException(400, "TON_CREDENTIAL_INPUT_INVALID")
    body = bytearray()
    try:
        async for chunk in request.stream():
            if len(body) + len(chunk) > 2048:
                raise ValueError
            body.extend(chunk)
        payload = json.loads(body)
        if (
            not isinstance(payload, dict)
            or set(payload) != {"api_key"}
            or not isinstance(payload["api_key"], str)
        ):
            raise ValueError
        return payload["api_key"]
    except (ValueError, UnicodeError):
        raise HTTPException(
            400, "TON_CREDENTIAL_INPUT_INVALID"
        ) from None
    finally:
        body.clear()


@router.put("/{provider}", response_model=ProviderCredentialOut)
async def replace(
    provider: Provider,
    request: Request, response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    _auth: Annotated[AuthContext, Depends(require_admin_write)],
) -> ProviderCredentialOut:
    response.headers["Cache-Control"] = "private, no-store"
    key = await _read_key(request)
    try:
        return await service.replace_key(db, provider, key)
    except TonCredentialError as exc:
        raise HTTPException(422, str(exc)) from None
