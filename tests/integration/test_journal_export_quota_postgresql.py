"""The USER daily checkpoint and file routes use a real isolated PostgreSQL database."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import func, select
from app.services.profile_history_service import list_profile_history_page

from app.identity import financial_read_dependency as read_owner_dependency
from app.models.journal_export_models import UserJournalExportCheckpoint
from app.models.user_models import User
from app.routes import profile_history_routes as profile_routes
from app.services import journal_export_quota as quota

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("db_clean")]


async def test_user_download_owner_scope_and_shared_one_daily_checkpoint(
    integration_session_factory, monkeypatch, tmp_path,
):
    async with integration_session_factory() as session, session.begin():
        owner, other = User(main_balance=Decimal('5'), bonus_balance=Decimal('0.4')), User(main_balance=Decimal('5'), bonus_balance=Decimal('0.4'))
        session.add_all([owner, other])
        await session.flush()
        own_id, other_id = int(owner.global_id), int(other.global_id)

    @asynccontextmanager
    async def real_db():
        async with integration_session_factory() as session:
            yield session

    monkeypatch.setattr(quota, "db_session", real_db)
    # The exact old authorization proof remains, with a real quota backend.
    async def authenticate(request: Request):
        if request.headers.get("Authorization") != "Bearer user-fixture":
            raise HTTPException(status_code=401)
        return SimpleNamespace(global_id=SimpleNamespace(value=own_id))

    async def resolve_owner(_db, *, global_id):
        assert global_id == own_id
        return SimpleNamespace(global_id=global_id)

    calls = []
    oversized = False
    payload = f"owner,amount\n{own_id},1\n"
    async def build_csv(global_id, category):
        calls.append((global_id, category))
        source = tmp_path / "own.csv"
        if oversized:
            with source.open("wb") as output:
                output.truncate(50_000_001)
        else:
            source.write_text(payload, encoding="utf-8")
        return source

    app = FastAPI()
    app.include_router(profile_routes.router)
    app.dependency_overrides[read_owner_dependency.require_auth_context] = authenticate
    app.dependency_overrides[read_owner_dependency.get_db] = lambda: object()
    monkeypatch.setattr(read_owner_dependency, "resolve_financial_read_owner", resolve_owner)
    monkeypatch.setattr(profile_routes, "_build_csv_export", build_csv)
    async def verified_recipient(global_id):
        assert global_id == own_id
        return 420123
    monkeypatch.setattr(profile_routes, "verified_export_recipient", verified_recipient)
    store = profile_routes.ProfileExportDownloadStore()
    monkeypatch.setattr(profile_routes, "_PROFILE_EXPORT_DOWNLOADS", store)
    owner_headers = {"Authorization": "Bearer user-fixture"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        legacy_path = f"/profile/history/export-ticket?category=all&format=csv&global_id={other_id:010d}"
        path = legacy_path + "&delivery=browser"
        assert (await client.post(path)).status_code == 401
        assert calls == []
        legacy = await client.post(legacy_path, headers=owner_headers)
        assert legacy.status_code == 409
        assert legacy.json()["detail"] == "JOURNAL_EXPORT_CLIENT_UPDATE_REQUIRED"
        assert calls == []
        async with integration_session_factory() as db:
            assert await db.get(UserJournalExportCheckpoint, own_id) is None
        response = await client.post(path, headers=owner_headers)
        assert response.status_code == 200, response.text
        assert calls == [(own_id, "all")]
        assert response.json()["paid"] is False
        ticket = response.json()["ticket"]
        try:
            target = "/profile/history/export-download"
            head = await client.head(target, params={"ticket": ticket})
            assert head.status_code == 200
            downloaded = await client.get(target, params={"ticket": ticket})
            assert downloaded.status_code == 200
            assert downloaded.text == payload
            assert f"{other_id}," not in downloaded.text
            assert downloaded.headers["cache-control"] == "private, no-store"
            assert (await client.get(target, params={"ticket": ticket})).status_code == 404
            assert (await client.post(path, headers=owner_headers)).status_code == 402
            assert (await client.get("/profile/history/export.csv", headers=owner_headers)).status_code == 402
            assert (await client.post(legacy_path + "&delivery=telegram", headers=owner_headers)).status_code == 402
            assert calls == [(own_id, "all")]
            policy = await client.get("/profile/history/export-policy", headers=owner_headers)
            assert policy.json()["free"] is False
            assert policy.json()["amount_efhc"] == "1.00000000"
            assert (await client.post(path + "&pay=true", headers=owner_headers)).status_code == 400
            paid_headers = {**owner_headers, "Idempotency-Key":"confirmed-paid-export"}
            paid = await client.post(path + "&pay=true", headers=paid_headers)
            assert paid.status_code == 200, paid.text
            assert paid.json()["paid"] is True
            async with integration_session_factory() as db:
                user = await db.get(User, own_id)
                assert user.bonus_balance == Decimal("0")
                assert user.main_balance == Decimal("4.4")
                history = await list_profile_history_page(db, global_id=own_id)
                assert all(item.reason != "journal_export" for item in history.items)
            paid_download = await client.get(target, params={"ticket":paid.json()["ticket"]})
            assert paid_download.status_code == 200
            async with integration_session_factory() as db:
                history = await list_profile_history_page(db, global_id=own_id)
                assert len([item for item in history.items if item.reason == "journal_export"]) == 1
            assert (await client.post(path + "&pay=true", headers=paid_headers)).status_code == 429
            oversized = True
            bad = await client.post(path + "&pay=true", headers={**owner_headers,"Idempotency-Key":"confirmed-oversize-export"})
            assert bad.status_code == 413
            async with integration_session_factory() as db:
                user = await db.get(User, own_id)
                assert user.bonus_balance == Decimal("0")
                assert user.main_balance == Decimal("4.4")
                history = await list_profile_history_page(db, global_id=own_id)
                assert len([item for item in history.items if item.reason == "journal_export"]) == 1
                assert all(item.reason not in {"journal_export_hold","journal_export_refund"} for item in history.items)
            unchanged = await client.get("/profile/history/export-policy", headers=owner_headers)
            assert unchanged.json()["next_free_at"] == policy.json()["next_free_at"]
        finally:
            store.release(ticket)

    # Across two independent sessions, exactly one allocation wins.
    today = datetime.now(UTC)
    pair = await asyncio.gather(
        quota.claim_user_export(other_id, now=today),
        quota.claim_user_export(other_id, now=today),
        return_exceptions=True,
    )
    claimed = [value for value in pair if isinstance(value, quota.ExportClaim)]
    assert len(claimed) == 1
    assert sum(isinstance(value, quota.ExportBusy) for value in pair) == 1
    assert await quota.transition_export_claim(claimed[0], "pending", "rejected")
    retry = await quota.claim_user_export(other_id, now=today)
    assert await quota.transition_export_claim(retry, "pending", "sending")
    assert await quota.transition_export_claim(retry, "sending", "sent")
    with pytest.raises(quota.ExportPaymentRequired):
        await quota.claim_user_export(other_id, now=today)
    later = await quota.claim_user_export(other_id, now=today + timedelta(days=31))
    assert later.paid is False
    async with integration_session_factory() as session:
        rows = await session.scalar(select(func.count()).select_from(UserJournalExportCheckpoint))
        assert rows == 2
