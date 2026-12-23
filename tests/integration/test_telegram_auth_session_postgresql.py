"""Real PostgreSQL Telegram adapter/session tests цикла 1619."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime

import pytest
from app.identity.auth_provider import AuthProvider
from app.identity.telegram_auth_session import (
    TelegramAuthSessionError,
    TelegramAuthSessionService,
)
from app.identity.telegram_init_data import TelegramInitDataAdapter
from app.identity.user_identities_storage_contract import (
    UserIdentityStatus,
)
from app.models.auth_models import AuthSession
from app.models.external_events_models import ProcessedExternalEvent
from app.models.identity_models import UserIdentity
from app.models.user_models import User
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("db_clean")]
NOW = datetime(2026, 7, 31, 0, 0, tzinfo=UTC)


def _verified(tg_id: int, label: str, first_name: str | None = "Test user", *, photo_url: str | None = None):
    received_hash = hashlib.sha256(label.encode("ascii")).hexdigest()
    payload = {
        "auth_date": str(int(NOW.timestamp())),
        "hash": received_hash,
        "user": {"id": tg_id, "first_name": first_name, "photo_url": photo_url},
    }
    adapter = TelegramInitDataAdapter(
        lambda _raw: payload,
        clock=lambda: NOW,
    )
    return adapter.verify(f"label={label}&hash={received_hash}")


@pytest.mark.asyncio
async def test_existing_identity_возвращает_тот_же_account(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session, session.begin():
        user = User()
        session.add(user)
        await session.flush()
        identity = UserIdentity(
            global_id=int(user.global_id),
            provider=AuthProvider.TELEGRAM.value,
            provider_subject="7001",
            status=UserIdentityStatus.ACTIVE.value,
            is_primary=True,
            is_verified=True,
            verified_at=NOW,
        )
        session.add(identity)
        await session.flush()
        expected = int(user.global_id)

    result = await TelegramAuthSessionService(
        integration_session_factory
    ).login(_verified(7001, "existing-identity", None))
    assert result.account.global_id.value == expected
    assert result.account.outcome == "existing_identity"


@pytest.mark.asyncio
async def test_account_без_identity_не_используется_как_telegram_fallback(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session, session.begin():
        user = User()
        session.add(user)
        await session.flush()
        existing_global_id = int(user.global_id)

    result = await TelegramAuthSessionService(
        integration_session_factory
    ).login(_verified(7002, "no-identity-account"))
    assert result.account.outcome == "registered"
    assert result.account.global_id.value != existing_global_id

    async with integration_session_factory() as session:
        users = await session.scalar(select(func.count(User.global_id)))
        identities = await session.scalar(
            select(func.count(UserIdentity.id)).where(
                UserIdentity.provider == "telegram",
                UserIdentity.provider_subject == "7002",
            )
        )
    assert int(users or 0) == 2
    assert int(identities or 0) == 1


@pytest.mark.asyncio
async def test_new_telegram_login_создаёт_account_identity_session(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    result = await TelegramAuthSessionService(
        integration_session_factory
    ).login(_verified(7003, "new-account"))
    assert result.account.outcome == "registered"

    async with integration_session_factory() as session:
        user = await session.scalar(
            select(User).where(
                User.global_id == result.account.global_id.value
            )
        )
        sessions = await session.scalar(
            select(func.count(AuthSession.id)).where(
                AuthSession.global_id
                == result.account.global_id.value
            )
        )
    assert user is not None
    assert int(user.global_id) == result.account.global_id.value
    assert int(sessions or 0) == 1


@pytest.mark.asyncio
async def test_repeat_login_открывает_тот_же_account_новой_session(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = TelegramAuthSessionService(integration_session_factory)
    first = await service.login(_verified(7004, "repeat-one"))
    second = await service.login(_verified(7004, "repeat-two"))
    assert first.account.global_id == second.account.global_id
    assert first.session.token != second.session.token


@pytest.mark.asyncio
async def test_exact_init_data_replay_отклоняется(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = TelegramAuthSessionService(integration_session_factory)
    verified = _verified(7005, "replay")
    await service.login(verified)
    with pytest.raises(TelegramAuthSessionError) as captured:
        await service.login(verified)
    assert captured.value.reason == "INIT_DATA_REPLAY"


@pytest.mark.asyncio
async def test_concurrent_first_login_создаёт_один_account(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = TelegramAuthSessionService(integration_session_factory)
    results = await asyncio.gather(
        *(
            service.login(_verified(7006, f"concurrent-{index}"))
            for index in range(6)
        )
    )
    global_ids = {item.account.global_id.value for item in results}
    assert len(global_ids) == 1
    assert len({item.session.token for item in results}) == 6

    async with integration_session_factory() as session:
        users = await session.scalar(
            select(func.count(User.global_id)).where(
                User.global_id.in_(global_ids)
            )
        )
        identities = await session.scalar(
            select(func.count(UserIdentity.id)).where(
                UserIdentity.provider_subject == "7006"
            )
        )
        replay_rows = await session.scalar(
            select(func.count(ProcessedExternalEvent.id)).where(
                ProcessedExternalEvent.provider
                == "telegram_init_data_auth"
            )
        )
    assert int(users or 0) == 1
    assert int(identities or 0) == 1
    assert int(replay_rows or 0) == 6


@pytest.mark.asyncio
async def test_new_telegram_account_requires_username_and_retry_is_atomic(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    service = TelegramAuthSessionService(integration_session_factory)
    verified = _verified(7007, "missing-name", None)
    with pytest.raises(TelegramAuthSessionError) as captured:
        await service.login(verified)
    assert captured.value.reason == "USERNAME_REQUIRED"
    async with integration_session_factory() as session:
        assert not await session.scalar(select(func.count(User.global_id)))
        assert not await session.scalar(select(func.count(UserIdentity.id)))
        assert not await session.scalar(select(func.count(AuthSession.id)))
    result = await service.login(verified, username="Manual name")
    assert result.account.outcome == "registered"
    async with integration_session_factory() as session:
        user = await session.get(User, result.account.global_id.value)
        assert user is not None
        assert user.username == "Manual name"


@pytest.mark.parametrize("kind", ["url", "provider"])
async def test_saved_avatar_survives_new_authenticated_session_and_rank_projection(
    integration_session_factory: async_sessionmaker[AsyncSession], kind: str,
) -> None:
    from app.identity.auth_runtime_services import AuthSessionService
    from app.schemas.profile_avatar_api_schemas import AvatarUpdate
    from app.services.profile_avatar_service import read_avatar, read_avatar_sources, update_avatar
    from app.services.rank_avatar_service import display_rank_avatar
    from app.crud.profile_avatar_crud import list_identities

    service = TelegramAuthSessionService(integration_session_factory)
    auth = AuthSessionService(integration_session_factory)
    first_photo = "https://example.com/telegram-avatar.png"
    new_photo = "https://example.com/telegram-avatar-renewed.png"
    first = await service.login(_verified(7008, "avatar-first", photo_url=first_photo))
    first_context = await auth.authenticate(first.session.token)
    owner = first_context.global_id.value
    crop = {"x": 21, "y": 78, "zoom": 175}
    selection = ({"kind": "url", "url": "https://example.com/custom-avatar.png", "crop": crop}
                 if kind == "url" else
                 {"kind": "provider", "identityId": str(first.account.identity_id), "crop": crop})
    async with integration_session_factory() as db:
        before = await read_avatar(db, owner=owner)
        saved = await update_avatar(db, owner=owner, payload=AvatarUpdate.model_validate({
            "preference": {"schemaVersion": 1, "selection": selection, "fallbackIcon": "EI-07"},
            "expectedRevision": before.revision,
        }))
        assert saved.preference.selection.model_dump(mode="json", exclude_unset=True) == selection
    assert await auth.revoke(first.session.token)

    # A new signed-provider login must resolve the same account, not reset the
    # saved selection. A missing new provider photo must not erase the old URL.
    second = await service.login(_verified(7008, "avatar-second", photo_url=None))
    second_context = await auth.authenticate(second.session.token)
    assert second_context.global_id == first_context.global_id
    assert second.session.token != first.session.token
    async with integration_session_factory() as db:
        restored = await read_avatar(db, owner=second_context.global_id.value)
        assert restored == saved
        sources = await read_avatar_sources(db, owner=owner)
        assert any(s.identityId == str(first.account.identity_id) and s.avatarUrl == first_photo for s in sources.items)
    assert await auth.revoke(second.session.token)

    # A renewed provider URL is projected from the same identity. A manually
    # selected URL is independent of the provider's renewed photograph.
    third = await service.login(_verified(7008, "avatar-third", photo_url=new_photo))
    third_context = await auth.authenticate(third.session.token)
    assert third_context.global_id == first_context.global_id
    async with integration_session_factory() as db:
        assert await read_avatar(db, owner=third_context.global_id.value) == saved
        user = await db.get(User, owner)
        assert user is not None
        rank = display_rank_avatar(user.meta, await list_identities(db, owner)).model_dump(mode="json")
        assert rank["kind"] == "photo"
        assert rank["src"] == (selection["url"] if kind == "url" else new_photo)
        assert rank["crop"] == crop
        if kind == "url":
            system = {"kind": "system", "systemId": "avatar-01"}
            switched = await update_avatar(db, owner=owner, retain_saved_url=True, payload=AvatarUpdate.model_validate({
                "preference": {"schemaVersion": 1, "selection": system, "fallbackIcon": "EI-07"},
                "expectedRevision": saved.revision,
            }))
            assert switched.savedUrl is not None
            assert switched.savedUrl.model_dump(mode="json") == selection
    if kind == "url":
        async with integration_session_factory() as db:
            restored = await read_avatar(db, owner=owner)
            assert restored.preference.selection.kind == "system"
            assert restored.savedUrl.model_dump(mode="json") == selection
            reselected = await update_avatar(db, owner=owner, retain_saved_url=True, payload=AvatarUpdate.model_validate({
                "preference": {"schemaVersion": 1, "selection": restored.savedUrl.model_dump(mode="json"), "fallbackIcon": "EI-07"},
                "expectedRevision": restored.revision,
            }))
            assert reselected.preference.selection.model_dump(mode="json") == selection
            removed = await update_avatar(db, owner=owner, retain_saved_url=True, remove_saved_url=True, payload=AvatarUpdate.model_validate({
                "preference": {"schemaVersion": 1, "selection": system, "fallbackIcon": "EI-07"},
                "expectedRevision": reselected.revision,
            }))
            assert removed.savedUrl is None
        async with integration_session_factory() as db:
            assert (await read_avatar(db, owner=owner)).savedUrl is None


async def test_bot_created_account_first_mini_app_entry_starts_tutorial_once(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from app.services.referral_service import onboard_user_at_first_creation
    from app.routes.auth_telegram_routes import issue_telegram_auth_session
    from fastapi import Response

    tg_id = 7040
    async with integration_session_factory() as db:
        created = await onboard_user_at_first_creation(
            db, tg_id=tg_id, username="Tutorial bot user",
        )
        assert created.created

    class Adapter:
        def verify(self, raw):
            return _verified(tg_id, raw)

    service = TelegramAuthSessionService(integration_session_factory)
    first = await issue_telegram_auth_session(
        response=Response(), init_data="bot-first-app-entry",
        body=None, _enabled=None, adapter=Adapter(), service=service,
    )
    assert first.account_outcome == "existing_identity"
    assert first.tutorial_first_entry is True
    second = await issue_telegram_auth_session(
        response=Response(), init_data="bot-repeat-app-entry",
        body=None, _enabled=None, adapter=Adapter(), service=service,
    )
    assert second.global_id == first.global_id
    assert second.account_outcome == "existing_identity"
    assert second.tutorial_first_entry is False
    async with integration_session_factory() as db:
        assert int(await db.scalar(select(func.count(User.global_id))) or 0) == 1
