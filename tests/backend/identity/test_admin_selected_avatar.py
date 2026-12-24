from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.schemas.profile_avatar_api_schemas import AvatarCrop
from app.schemas.ranks_schemas import RankAvatarOut
from app.services.admin import admin_users_read_service as service


def test_admin_selected_global_id_avatar_projection(monkeypatch):
    owner = 42
    dt = datetime(2026, 12, 25, tzinfo=timezone.utc)
    row = SimpleNamespace(
        global_id=owner, username="selected", is_active=True, is_vip=False,
        ton_wallet=None, main_balance=Decimal("3"), bonus_balance=Decimal("1"),
        available_kwh=Decimal("2"), total_generated_kwh=Decimal("5"),
        active_panels_count=1, last_seen_at=dt, last_sync_at=dt,
        created_at=dt, updated_at=dt, vip_checked_at=None, vip_since=None,
        temporal_enabled=False,
    )
    db = object()
    get_row = AsyncMock(return_value=row)
    avatar = RankAvatarOut(
        kind="photo", src="https://example.com/selected.png",
        crop=AvatarCrop(x=25, y=75, zoom=150),
    )
    read_avatars = AsyncMock(return_value={
        owner: avatar, 43: RankAvatarOut(system_id="avatar-02"),
    })
    monkeypatch.setattr(service.crud, "get_detail_row", get_row)
    monkeypatch.setattr(service, "read_rank_avatars", read_avatars)

    detail = asyncio.run(service.get_user_detail(db, global_id="0000000042"))
    get_row.assert_awaited_once_with(db, global_id="0000000042")
    read_avatars.assert_awaited_once_with(db, [owner])
    assert detail.global_id == "0000000042"
    assert detail.avatar.model_dump() == avatar.model_dump()
    assert set(detail.avatar.model_dump()) == {"kind", "system_id", "src", "crop"}

    read_avatars.return_value = {}
    fallback = asyncio.run(service.get_user_detail(db, global_id="0000000042"))
    assert fallback.avatar.system_id == "avatar-01"
    assert fallback.avatar.kind == "system"
