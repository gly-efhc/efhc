from __future__ import annotations

from types import SimpleNamespace

import pytest
from app.lib.ton_address import to_friendly_ton_address
from app.routes.admin_users_routes import admin_users_resolve_provider
from app.crud.admin.admin_users_read_crud import get_detail_row
from fastapi import HTTPException
from sqlalchemy import text

pytestmark = pytest.mark.asyncio


class _Result:
    def __init__(self, global_ids: list[int]) -> None:
        self._rows = [SimpleNamespace(global_id=value) for value in global_ids]

    def fetchall(self):
        return list(self._rows)


class _Db:
    def __init__(self, global_ids: list[int]) -> None:
        self.global_ids = global_ids
        self.sql = ""
        self.params = None

    async def execute(self, statement, params):
        self.sql = str(statement)
        self.params = params
        return _Result(self.global_ids)


async def test_проверка_provider_resolver_возвращает_один_global_id() -> None:
    db = _Db([8000000006])

    result = await admin_users_resolve_provider(
        q="  provider-subject-6  ",
        ctx=object(),
        db=db,
    )

    assert result.global_id == "8000000006"
    assert db.params == {
        "subject": "provider-subject-6",
        "username": "provider-subject-6",
        "global_id_value": None,
        "ton_wallet": None,
    }
    assert "u.global_id = CAST(:global_id_value AS BIGINT)" in db.sql
    assert "LOWER(u.username) = LOWER(:username)" in db.sql
    assert "ui.provider_subject = :subject" in db.sql
    assert "ui.provider = 'ton' AND ui.provider_subject = :ton_wallet" in db.sql
    assert "wb.wallet_address = :ton_wallet" in db.sql
    assert "wb.wallet_address = :subject" in db.sql
    assert "ui.status = 'active'" in db.sql
    assert "ui.is_verified = TRUE" in db.sql
    assert "wb.is_active = TRUE" in db.sql
    assert "wb.proof_verified = TRUE" in db.sql
    assert "LIKE" not in db.sql.upper()


async def test_проверка_provider_resolver_возвращает_404_для_unknown_identifier() -> None:
    db = _Db([])

    with pytest.raises(HTTPException) as excinfo:
        await admin_users_resolve_provider(
            q="unknown-provider-subject",
            ctx=object(),
            db=db,
        )

    assert excinfo.value.status_code == 404


async def test_проверка_provider_resolver_отклоняет_conflicting_owners() -> None:
    db = _Db([8000000006, 8000000007])

    with pytest.raises(HTTPException) as excinfo:
        await admin_users_resolve_provider(
            q="conflicting-provider-subject",
            ctx=object(),
            db=db,
        )

    assert excinfo.value.status_code == 409


async def test_проверка_provider_resolver_нормализует_global_id_и_username() -> None:
    gid_db = _Db([8000000006])
    await admin_users_resolve_provider(q="8000000006", ctx=object(), db=gid_db)
    assert gid_db.params["global_id_value"] == 8000000006
    assert gid_db.params["username"] == "8000000006"

    username_db = _Db([8000000007])
    await admin_users_resolve_provider(q="@user_0007", ctx=object(), db=username_db)
    assert username_db.params["global_id_value"] is None
    assert username_db.params["username"] == "user_0007"

async def test_provider_resolver_postgres_all_exact_parameters(db_session) -> None:
    owner = 8000000061
    other = 8000000062
    identity_ton = "0:" + "ab" * 32
    binding_ton = "0:" + "cd" * 32
    inactive_ton = "0:" + "ef" * 32
    unverified_ton = "0:" + "12" * 32

    for gid in (owner, other):
        await db_session.execute(
            text("""
                INSERT INTO efhc_core.users (
                    global_id, username, is_vip, is_active, main_balance, bonus_balance,
                    total_generated_kwh, exchanged_kwh_total, created_at, updated_at
                ) VALUES (:gid, :username, FALSE, TRUE, 0, 0, 0, 0, NOW(), NOW())
            """),
            {"gid": gid, "username": f"resolver_{gid}"},
        )

    identities = [
        ("telegram", "7812345678123", owner, "active", True),
        ("ton", identity_ton, owner, "active", True),
        ("google", "google-exact-fixture", owner, "active", True),
        ("apple", "apple-exact-fixture", owner, "active", True),
        ("facebook", "facebook-exact-fixture", owner, "active", True),
        ("discord", "discord-exact-fixture", owner, "active", True),
        ("github", "github-exact-fixture", owner, "active", True),
        ("google", "disabled-fixture", owner, "disabled", True),
        ("apple", "revoked-fixture", owner, "revoked", True),
        ("facebook", "unverified-fixture", owner, "active", False),
        ("discord", "conflict-fixture", owner, "active", True),
        ("github", "conflict-fixture", other, "active", True),
    ]
    for provider, subject, gid, state, verified in identities:
        await db_session.execute(
            text("""
                INSERT INTO efhc_core.user_identities
                    (global_id, provider, provider_subject, status, is_verified, verified_at)
                VALUES (:gid, :provider, :subject, :state, :verified,
                        CASE WHEN CAST(:verified AS BOOLEAN) THEN NOW() ELSE NULL END)
            """),
            {"gid": gid, "provider": provider, "subject": subject,
             "state": state, "verified": verified},
        )

    # Only verified explicit public usernames, never raw subjects or private email.
    for provider, subject, handle in [
        ("telegram", "7812345678123", "fixture_telegram"),
        ("github", "github-exact-fixture", "fixture-github"),
        ("facebook", "unverified-fixture", "not_verified"),
        ("google", "google-exact-fixture", "private_email@example.com"),
        ("discord", "conflict-fixture", "123456789"),
        ("ton", identity_ton, "not_social"),
    ]:
        await db_session.execute(
            text("""UPDATE efhc_core.user_identities
                SET metadata = jsonb_build_object('username', CAST(:handle AS TEXT))
                WHERE global_id = :gid AND provider = :provider AND provider_subject = :subject
            """),
            {"gid": owner, "provider": provider, "subject": subject, "handle": handle},
        )
    row = await get_detail_row(db_session, global_id=str(owner))
    assert row.public_social_handles == [
        {"provider": "telegram", "username": "fixture_telegram"},
        {"provider": "github", "username": "fixture-github"},
    ]
    other_row = await get_detail_row(db_session, global_id=str(other))
    assert other_row.public_social_handles == []

    bindings = [
        (90161, binding_ton, True, True),
        (90162, inactive_ton, False, True),
        (90163, unverified_ton, True, False),
    ]
    for wallet_id, wallet, active, verified in bindings:
        await db_session.execute(
            text("""
                INSERT INTO efhc_core.wallet_bindings
                    (id, global_id, wallet_address, is_active, proof_verified, proof_verified_at)
                VALUES (:id, :gid, :wallet, :active, :verified,
                        CASE WHEN CAST(:verified AS BOOLEAN) THEN NOW() ELSE NULL END)
            """),
            {"id": wallet_id, "gid": owner, "wallet": wallet,
             "active": active, "verified": verified},
        )

    queries = [
        str(owner),
        f"@RESOLVER_{owner}",
        *(subject for _, subject, _, _, _ in identities[:7]),
        binding_ton,
        identity_ton.upper(),
        binding_ton.upper(),
        to_friendly_ton_address(identity_ton),
        to_friendly_ton_address(identity_ton, bounceable=False),
        to_friendly_ton_address(binding_ton),
        to_friendly_ton_address(binding_ton, bounceable=False),
    ]
    for query in queries:
        found = await admin_users_resolve_provider(q=query, ctx=object(), db=db_session)
        assert found.global_id == str(owner), query

    for query in (
        "google-exact", "GOOGLE-EXACT-FIXTURE", "disabled-fixture",
        "revoked-fixture", "unverified-fixture", inactive_ton,
        to_friendly_ton_address(inactive_ton), unverified_ton,
        to_friendly_ton_address(unverified_ton), "unknown-fixture",
    ):
        with pytest.raises(HTTPException) as excinfo:
            await admin_users_resolve_provider(q=query, ctx=object(), db=db_session)
        assert excinfo.value.status_code == 404, query

    with pytest.raises(HTTPException) as excinfo:
        await admin_users_resolve_provider(q="conflict-fixture", ctx=object(), db=db_session)
    assert excinfo.value.status_code == 409
