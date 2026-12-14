from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError
from app.identity.types import GlobalId
from app.routes import profile_avatar_routes as routes
from app.schemas.profile_avatar_api_schemas import ProfileUsernameUpdate


@pytest.mark.asyncio
async def test_profile_username_route_uses_authenticated_owner(monkeypatch):
    db = AsyncMock()
    save = AsyncMock(return_value="Name")
    monkeypatch.setattr(routes, "update_profile_username", save)
    response = Response()
    context = SimpleNamespace(global_id=GlobalId.from_external("1234567890"))
    result = await routes.put_profile_username(ProfileUsernameUpdate(username="Name"), response, context, db)
    assert result.global_id == "1234567890"
    assert result.username == "Name"
    assert response.headers["Cache-Control"] == "no-store"
    save.assert_awaited_once_with(db, global_id=1234567890, username="Name")


def test_profile_username_payload_cannot_select_owner():
    with pytest.raises(ValidationError):
        ProfileUsernameUpdate.model_validate({"username": "Name", "global_id": "1234567890"})


@pytest.mark.asyncio
async def test_profile_username_route_rejects_unavailable_owner(monkeypatch):
    read = AsyncMock(side_effect=routes.ProfileUsernameError("profile_unavailable"))
    monkeypatch.setattr(routes, "read_profile_username", read)
    context = SimpleNamespace(global_id=GlobalId.from_external("1234567890"))
    with pytest.raises(HTTPException) as error:
        await routes.get_profile_username(Response(), context, AsyncMock())
    assert error.value.status_code == 404
