from unittest.mock import AsyncMock

import pytest
from app.services import user_profile_service as service


@pytest.mark.asyncio
async def test_username_save_is_owner_scoped_and_committed(monkeypatch):
    db = AsyncMock()
    write = AsyncMock(return_value="Имя пользователя")
    monkeypatch.setattr(service.user_crud, "set_profile_username", write)
    result = await service.update_profile_username(
        db, global_id=1234567890, username="  Имя пользователя  ",
    )
    assert result == "Имя пользователя"
    write.assert_awaited_once_with(db, global_id=1234567890, username=result)
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("name,code", [("", "username_required"), ("  ", "username_required"), ("x" * 65, "username_too_long")])
async def test_invalid_username_does_not_write(monkeypatch, name, code):
    db = AsyncMock()
    write = AsyncMock()
    monkeypatch.setattr(service.user_crud, "set_profile_username", write)
    with pytest.raises(service.ProfileUsernameError, match=code):
        await service.update_profile_username(db, global_id=1234567890, username=name)
    write.assert_not_awaited()
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_or_inactive_owner_does_not_commit(monkeypatch):
    db = AsyncMock()
    write = AsyncMock(return_value=None)
    monkeypatch.setattr(service.user_crud, "set_profile_username", write)
    with pytest.raises(service.ProfileUsernameError, match="profile_unavailable"):
        await service.update_profile_username(db, global_id=1234567890, username="Name")
    db.commit.assert_not_awaited()
