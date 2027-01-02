"""PostgreSQL qualification canonical owner цикла 1644."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.core.errors_core import (
    NotFoundError,
    TasksError,
    TelegramTaskActivationError,
)
from app.services.ranks_service import (
    get_leaderboard_page,
    get_user_rank_and_top,
    rebuild_rank_snapshot,
)
from app.services.tasks_service import (
    admin_create_task,
    admin_update_task,
    claim_task_bonus,
    complete_task,
    confirm_ad_view_and_credit,
    get_task_bonus_earned_total,
    list_available_tasks,
    list_task_bonus_log,
    list_user_tasks,
)
from app.services.wallets_service import (
    has_active_wallet,
    list_wallets,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration


async def _seed_owner(
    db: AsyncSession,
    *,
    tg_id: int | None,
    total_kwh: str,
) -> int:
    global_id = int(
        (
            await db.execute(
                text(
                    """
                    INSERT INTO efhc_core.users (
                        is_active,
                        total_generated_kwh
                    ) VALUES (
                        TRUE,
                        :total_kwh
                    )
                    RETURNING global_id
                    """
                ),
                {"total_kwh": total_kwh},
            )
        ).scalar_one()
    )
    # A protected historical aggregate must equal its panel history.
    if Decimal(total_kwh)>0:
        await db.execute(text(
            "INSERT INTO efhc_core.panels(global_id,public_id,is_active,is_archived,"
            "activated_at,expires_at,archived_at,last_generated_at,generated_kwh) "
            "VALUES (:gid,:pid,false,true,now()-interval '181 days',"
            "now()-interval '1 day',now()-interval '1 day',now()-interval '1 day',:kwh)"
        ), {"gid":global_id,"pid":f"PNL-{global_id:08d}","kwh":Decimal(total_kwh)})
    if tg_id is not None:
        await db.execute(
            text(
                """
                INSERT INTO efhc_core.user_identities (
                    global_id, provider, provider_tenant, provider_subject,
                    status, is_primary, is_verified, verified_at,
                    created_at, updated_at
                ) VALUES (
                    :global_id, 'telegram', 'default', :subject,
                    'active', true, true, NOW(), NOW(), NOW()
                )
                """
            ),
            {"global_id": global_id, "subject": str(int(tg_id))},
        )
    return global_id


@pytest.mark.asyncio
async def test_ton_only_задачи_кошельки_и_рейтинг_используют_global_owner(
    db_session: AsyncSession,
) -> None:
    ton_global_id = await _seed_owner(
        db_session,
        tg_id=None,
        total_kwh="12.00000000",
    )
    telegram_global_id = await _seed_owner(
        db_session,
        tg_id=916440001,
        total_kwh="7.00000000",
    )
    await db_session.execute(
        text(
            """
            INSERT INTO efhc_core.tasks (
                code,
                title,
                type,
                active,
                bonus_efhc,
                limit_per_user,
                performed_count
            ) VALUES (
                'owner_ad_fixture',
                'Cycle 1644 ad',
                'watch_ad',
                TRUE,
                '1.25000000',
                1,
                0
            )
            ON CONFLICT (code) DO NOTHING
            """
        )
    )
    await db_session.execute(
        text(
            """
            INSERT INTO efhc_core.wallet_bindings (
                global_id,
                wallet_address,
                is_primary,
                is_active,
                proof_verified
            ) VALUES (
                :global_id,
                :wallet_address,
                TRUE,
                TRUE,
                TRUE
            )
            """
        ),
        {
            "global_id": ton_global_id,
            "wallet_address": "0:" + ("44" * 32),
        },
    )
    await db_session.commit()

    pending = await complete_task(
        db_session,
        global_id=ton_global_id,
        task_code="owner_ad_fixture",
        proof={},
        idempotency_key="owner-ad-credit-fixture",
    )
    assert pending["ok"] is True
    assert pending["bonus_efhc"] == Decimal("0")

    credited = await confirm_ad_view_and_credit(
        db_session,
        global_id=ton_global_id,
        task_code="owner_ad_fixture",
        provider="test",
        provider_ref="owner-ad-provider-fixture",
        bonus_efhc=Decimal("1.25000000"),
        idempotency_key="owner-ad-credit-fixture",
    )
    assert credited["ok"] is True
    assert credited["bonus_efhc"] == Decimal("1.25000000")

    owner_row = (
        await db_session.execute(
            text(
                """
                SELECT global_id
                  FROM efhc_core.task_bonus_log
                 WHERE idempotency_key = :idk
                """
            ),
            {"idk": "owner-ad-credit-fixture"},
        )
    ).one()
    assert int(owner_row.global_id) == ton_global_id

    tasks = await list_available_tasks(
        db_session,
        global_id=ton_global_id,
    )
    assert any(
        item.task_code == "owner_ad_fixture"
        for item in tasks.items
    )
    rewards = await list_task_bonus_log(
        db_session,
        global_id=ton_global_id,
    )
    assert len(rewards.items) == 1

    wallets = await list_wallets(
        db_session,
        global_id=f"{ton_global_id:010d}",
    )
    assert len(wallets) == 1
    assert await has_active_wallet(
        db_session,
        global_id=f"{ton_global_id:010d}",
    )

    meta = await rebuild_rank_snapshot(db_session)
    assert meta.total_users >= 2
    me, top, _ = await get_user_rank_and_top(
        db_session,
        global_id=ton_global_id,
        top_limit=10,
    )
    assert me is not None
    assert me.global_id == ton_global_id
    assert any(
        item.global_id == telegram_global_id
        for item in top
    )

    page, _, _ = await get_leaderboard_page(
        db_session,
        after_cursor=None,
        page_size=10,
        global_read=True,
    )
    assert any(item.global_id == ton_global_id for item in page)


@pytest.mark.asyncio
async def test_canonical_global_owner_разрешает_задачи_и_кошелёк(
    db_session: AsyncSession,
) -> None:
    global_id = await _seed_owner(
        db_session,
        tg_id=916440002,
        total_kwh="1.00000000",
    )
    await db_session.execute(
        text(
            """
            INSERT INTO efhc_core.wallet_bindings (
                global_id,
                wallet_address,
                is_primary,
                is_active,
                proof_verified
            ) VALUES (
                :global_id,
                :wallet_address,
                TRUE,
                TRUE,
                TRUE
            )
            """
        ),
        {
            "global_id": global_id,
            "wallet_address": "0:" + ("45" * 32),
        },
    )
    await db_session.commit()

    by_global = await list_wallets(
        db_session,
        global_id=f"{global_id:010d}",
    )
    assert len(by_global) == 1
    assert await has_active_wallet(
        db_session,
        global_id=f"{global_id:010d}",
    )



@pytest.mark.asyncio
async def test_hourly_rank_claim_and_write_only_changed(db_session):
    from datetime import UTC, datetime, timedelta

    from app.services.ranks_service import run_hourly_rank_update_if_due
    from sqlalchemy import text

    first = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(minutes=15)
    await db_session.execute(text(
        "INSERT INTO efhc_core.users (global_id,total_generated_kwh) "
        "VALUES (991001,10),(991002,5)"
    ))
    await db_session.execute(text(
        "INSERT INTO efhc_core.panels(global_id,public_id,is_active,is_archived,"
        "activated_at,expires_at,archived_at,last_generated_at,generated_kwh) "
        "SELECT global_id,'PNL-'||lpad(global_id::text,8,'0'),false,true,"
        "now()-interval '181 days',now()-interval '1 day',now()-interval '1 day',"
        "now()-interval '1 day',total_generated_kwh FROM efhc_core.users "
        "WHERE global_id IN (991001,991002)"
    ))
    await db_session.commit()

    async def rows():
        result = await db_session.execute(text(
            "SELECT global_id,rank_position,rank_calculated_at,xmin::text "
            "FROM efhc_core.users WHERE global_id IN (991001,991002) ORDER BY global_id"
        ))
        out = result.all()
        await db_session.rollback()
        return out

    meta, ran, claim = await run_hourly_rank_update_if_due(db_session, now=first)
    assert ran and claim == first.replace(minute=0)
    before = await rows()
    assert [r[1] for r in before] == [1,2]
    _, ran, _ = await run_hourly_rank_update_if_due(db_session, now=first+timedelta(minutes=20))
    assert not ran and await rows() == before
    meta2, ran, _ = await run_hourly_rank_update_if_due(db_session, now=first+timedelta(hours=1))
    assert ran and meta2.snapshot_at > meta.snapshot_at
    assert await rows() == before  # no new tuple versions for unchanged ranks
    await db_session.execute(text(
        "UPDATE efhc_core.users SET total_generated_kwh=20 WHERE global_id=991002"
    ))
    await db_session.execute(text(
        "UPDATE efhc_core.panels SET generated_kwh=20 WHERE global_id=991002"
    ))
    await db_session.commit()
    after_energy = await rows()
    assert [r[1] for r in after_energy] == [1,2]  # individual changes don't move rank
    # The new live read sees the same current score and dense rank without
    # changing any hourly row, xmin, or financial checkpoint.
    from app.crud.temporal_energy_projection import stream_live_rank_snapshot

    live_rows = await stream_live_rank_snapshot(
        db_session, as_of=first+timedelta(hours=1, minutes=1)
    )
    try:
        live_values = [row async for row in live_rows]
    finally:
        await live_rows.close()
    assert [(int(gid), Decimal(score), int(rank))
            for valid, gid, score, rank in live_values if valid] == [
        (991002, Decimal("20"), 1), (991001, Decimal("10"), 2),
    ]
    assert await rows() == after_energy
    _, ran, _ = await run_hourly_rank_update_if_due(db_session, now=first+timedelta(hours=2))
    assert ran and [r[1] for r in await rows()] == [2,1]


@pytest.mark.asyncio
async def test_rank_context_is_bounded_even_with_many_equal_scores(db_session):
    from app.crud import ranks_crud

    await db_session.execute(text(
        "INSERT INTO efhc_core.users(global_id,rank_position) "
        "SELECT g,1 FROM generate_series(991100,991199) g"
    ))
    middle = (await ranks_crud.read_owner_context(db_session,991150,2)).all()
    assert [r[0] for r in middle] == list(range(991148,991153))
    first = (await ranks_crud.read_owner_context(db_session,991100,2)).all()
    assert [r[0] for r in first] == [991100,991101,991102]
    last = (await ranks_crud.read_owner_context(db_session,991199,2)).all()
    assert [r[0] for r in last] == [991197,991198,991199]
    await db_session.rollback()


@pytest.mark.asyncio
async def test_telegram_membership_is_authoritative_russian_and_one_time(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the external Telegram API boundary is replaced; DB and bank are real."""
    from aiogram import Bot
    from app.integrations import telegram_bot_api

    member_gid = await _seed_owner(db_session, tg_id=916440011, total_kwh="0")
    other_gid = await _seed_owner(db_session, tg_id=916440012, total_kwh="0")
    unlinked_gid = await _seed_owner(db_session, tg_id=None, total_kwh="0")
    for gid, language in ((member_gid, "ru"), (other_gid, "en"), (unlinked_gid, "ru")):
        await db_session.execute(text(
            "INSERT INTO efhc_core.user_notification_preferences(global_id,language) "
            "VALUES (:gid,:language)"
        ), {"gid": gid, "language": language})
    task_id = int((await db_session.execute(text("""
        INSERT INTO efhc_core.tasks(code,title,type,active,bonus_efhc,limit_per_user,performed_count,meta)
        VALUES ('efhc_membership_ru_fixture','EFHC group','join_channel',false,0.1,1,0,
                CAST(:meta AS jsonb))
        RETURNING id
    """), {"meta": '{"channels":["@EnergyForHumanity"],"audience_language":"ru"}'})).scalar_one())
    await db_session.commit()

    # Simulated official transport responses; exercise the real adapter and service.
    monkeypatch.setattr(telegram_bot_api.settings, "BOT_TOKEN", "123456789:TEST-token", raising=False)
    bot_id = 916440099
    role = "administrator"
    membership = SimpleNamespace(status="restricted", is_member=False)

    async def get_chat_member(self, chat_id, user_id):
        assert chat_id == "@EnergyForHumanity"
        if user_id == bot_id:
            return SimpleNamespace(status=role)
        assert user_id == 916440011
        return membership

    bot_me = AsyncMock(return_value=SimpleNamespace(id=bot_id))
    monkeypatch.setattr(Bot, "get_me", bot_me)
    monkeypatch.setattr(Bot, "get_chat_member", get_chat_member)

    role = "member"
    with pytest.raises(TelegramTaskActivationError) as denied:
        await admin_update_task(db_session, task_id, {"is_active": True})
    assert denied.value.details["reason"] == "telegram_bot_not_admin"
    await db_session.rollback()
    active = (await db_session.execute(text("SELECT active FROM efhc_core.tasks WHERE id=:id"),
                                       {"id": task_id})).scalar_one()
    assert active is False
    role = "administrator"
    enabled = await admin_update_task(db_session, task_id, {"is_active": True})
    assert enabled and enabled["is_active"] is True
    same = await admin_update_task(db_session, task_id, {"bonus_efhc": "0.10000000"})
    assert same and same["is_active"] is True
    assert bot_me.await_count == 2

    def claim(gid):
        return claim_task_bonus(db_session, global_id=gid, task_id=task_id,
                                idempotency_key=f"task-claim:G{gid:010d}:{task_id}")

    ru_items, _ = await list_user_tasks(db_session, global_id=member_gid, after_id=task_id-1, limit=10)
    en_items, _ = await list_user_tasks(db_session, global_id=other_gid, after_id=task_id-1, limit=10)
    assert any(item["task_id"] == task_id for item in ru_items)
    assert all(item["task_id"] != task_id for item in en_items)
    with pytest.raises(NotFoundError):
        await claim(other_gid)
    await db_session.rollback()
    with pytest.raises(TasksError, match="Telegram account is required"):
        await claim(unlinked_gid)
    await db_session.rollback()
    assert bot_me.await_count == 2
    role = "member"
    with pytest.raises(TasksError, match="Telegram verification unavailable"):
        await claim(member_gid)
    await db_session.rollback()
    role = "administrator"
    with pytest.raises(TasksError, match="Telegram membership required"):
        await claim(member_gid)
    await db_session.rollback()
    membership = SimpleNamespace(status="restricted", is_member=True)
    result = await claim(member_gid)
    assert result.ok and result.bonus_efhc == Decimal("0.10000000")
    assert result.user_bonus_balance == Decimal("0.10000000")
    membership = SimpleNamespace(status="left")
    replay = await claim(member_gid)
    assert replay.detail == "already_paid"
    assert replay.user_bonus_balance == result.user_bonus_balance
    assert bot_me.await_count == 5
    row = (await db_session.execute(text("""
        SELECT t.performed_count,s.paid,s.bonus_amount_efhc,s.paid_tx_id
          FROM efhc_core.tasks t JOIN efhc_core.task_submissions s ON s.task_id=t.id
         WHERE t.id=:task_id AND s.global_id=:gid
    """), {"task_id": task_id,"gid": member_gid})).one()
    assert row[0:3] == (1, True, Decimal("0.10000000"))
    assert row.paid_tx_id is not None
    assert await get_task_bonus_earned_total(db_session, global_id=member_gid) == Decimal("0.10000000")

@pytest.mark.asyncio
async def test_telegram_membership_multiple_and_all_audiences_use_real_db_and_bank(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aiogram import Bot
    from app.integrations import telegram_bot_api
    from app.routes.admin_tasks_routes import (
        list_task_submissions_admin,
        list_tasks_admin,
    )
    from fastapi import Response

    owners = {}
    for index, language in enumerate(("ru", "pt", "pt-BR", "vi", "en", None)):
        gid = await _seed_owner(db_session, tg_id=916441001 + index, total_kwh="0")
        owners[language] = gid
        if language is not None:
            await db_session.execute(text(
                "INSERT INTO efhc_core.user_notification_preferences(global_id,language) VALUES (:gid,:language)"
            ), {"gid": gid, "language": language})
    await db_session.commit()
    monkeypatch.setattr(telegram_bot_api.settings, "BOT_TOKEN", "123456789:TEST-token", raising=False)
    role = "member"
    bot = 916441099

    async def get_chat_member(self, chat_id, user_id):
        assert chat_id == "@EnergyForHumanity"
        if user_id == bot:
            return SimpleNamespace(status=role)
        return SimpleNamespace(status="member" if user_id == 916441003 else "left")

    monkeypatch.setattr(Bot, "get_me", AsyncMock(return_value=SimpleNamespace(id=bot)))
    monkeypatch.setattr(Bot, "get_chat_member", get_chat_member)

    payload = {"code":"efhc_membership_multi_fixture", "title":"Telegram audience",
               "kind":"join_channel", "bonus_efhc":"0.1", "is_active":True,
               "limit_per_user":1, "meta":{"channels":["@EnergyForHumanity"], "audience_languages":["ru","pt-BR","vi"]}}
    with pytest.raises(TelegramTaskActivationError) as denied:
        await admin_create_task(db_session, payload)
    assert denied.value.details["reason"] == "telegram_bot_not_admin"
    await db_session.rollback()
    role = "administrator"
    created = await admin_create_task(db_session, payload)
    task_id = int(created["id"])

    async def listed(gid):
        rows, _ = await list_user_tasks(db_session, global_id=gid, after_id=task_id-1, limit=10)
        return any(row["task_id"] == task_id for row in rows)

    def claim(gid):
        return claim_task_bonus(db_session, global_id=gid, task_id=task_id,
                                idempotency_key=f"task-claim:G{gid:010d}:{task_id}")

    for language, gid in owners.items():
        assert await listed(gid) == (language in {"ru","pt-BR","vi"})
    for language in ("pt","en",None):
        with pytest.raises(NotFoundError):
            await claim(owners[language])
        await db_session.rollback()
    with pytest.raises(TasksError, match="Telegram membership required"):
        await claim(owners["vi"])
    await db_session.rollback()
    result = await claim(owners["pt-BR"])
    assert result.ok and result.bonus_efhc == Decimal("0.10000000")
    assert (await claim(owners["pt-BR"])).detail == "already_paid"

    role = "member"
    with pytest.raises(TelegramTaskActivationError):
        await admin_update_task(db_session, task_id, {"meta":{"channels":["@EnergyForHumanity"],"audience_languages":[]}})
    await db_session.rollback()
    assert not await listed(owners["en"])
    role = "administrator"
    all_task = await admin_update_task(db_session, task_id, {"meta":{"channels":["@EnergyForHumanity"],"audience_languages":[]}})
    assert all_task and all_task["meta"]["audience_languages"] == []
    for gid in owners.values():
        assert await listed(gid)
    for malformed in (["ru","fake"], ["ru","ru"], None, "ru"):
        with pytest.raises(TelegramTaskActivationError) as invalid:
            await admin_update_task(db_session, task_id, {"meta":{"channels":["@EnergyForHumanity"],"audience_languages":malformed}})
        assert invalid.value.details["reason"] == "telegram_audience_invalid"
        await db_session.rollback()

    # Explicit all still cannot pay through the old completion journal or bypass membership.
    with pytest.raises(ValueError, match="canonical claim"):
        await complete_task(db_session, global_id=owners["en"], task_code=payload["code"],
                            proof={}, idempotency_key="legacy-all-language-attempt")
    await db_session.rollback()
    with pytest.raises(TasksError, match="Telegram membership required"):
        await claim(owners["en"])
    await db_session.rollback()
    assert (await claim(owners["pt-BR"])).detail == "already_paid"
    assert (await db_session.execute(text("SELECT performed_count FROM efhc_core.tasks WHERE id=:id"),
                                     {"id":task_id})).scalar_one() == 1

    # Actual route response has datetime and decimal fields; ETag must be present.
    response = Response()
    tasks = await list_tasks_admin(response, limit=50, cursor=None, q="Telegram audience", active=None, db=db_session)
    assert tasks.items and response.headers.get("etag")
    replay_response = Response()
    await list_tasks_admin(replay_response, limit=50, cursor=None, q="Telegram audience", active=None, db=db_session)
    assert replay_response.headers["etag"] == response.headers["etag"]
    submissions_response = Response()
    submissions = await list_task_submissions_admin(submissions_response, task_id=task_id, limit=50,
                                                    cursor=None, status_filter=None, db=db_session)
    assert submissions.items and submissions_response.headers.get("etag")


@pytest.mark.asyncio
async def test_website_redirect_attempt_is_one_time_and_not_website_view(
    db_session: AsyncSession, integration_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import timedelta
    from urllib.parse import urlencode

    from app.identity.auth_runtime_services import AuthSessionService
    from app.identity.task_visit_attempt import (
        VISIT_AUDIENCE,
        WebsiteVisitActivationError,
        create_jwt_token,
    )
    from app.identity.types import GlobalId
    from app.routes.tasks_routes import (
        open_website_visit,
        redirect_website_visit,
    )
    from app.services.tasks_service import moderate_submission_and_pay
    from fastapi import Request

    # CI get_settings() intentionally reads fresh environment each call.
    monkeypatch.setenv(
        "SECRET_KEY",
        "synthetic-website-fixture-signing-key-not-for-production",
    )
    gid = await _seed_owner(db_session, tg_id=916443001, total_kwh="0")
    other = await _seed_owner(db_session, tg_id=916443002, total_kwh="0")
    await db_session.commit()
    sessions = AuthSessionService(integration_session_factory)

    async def context_for(owner):
        identity = (await db_session.execute(text(
            "SELECT id FROM efhc_core.user_identities WHERE global_id=:gid"
        ), {"gid": owner})).scalar_one()
        await db_session.rollback()
        issued = await sessions.issue(global_id=GlobalId(owner), identity_id=int(identity), ttl=timedelta(hours=1))
        return await sessions.authenticate(issued.token)

    context = await context_for(gid)
    foreign = await context_for(other)
    target = "https://example.org/visit?q=1#section"
    meta = {"template":{"id":"website_visit"}, "automatic":{"action":"visit","platform":"web","target_url":target}}
    task = await admin_create_task(db_session, {
        "code":"visit_fixture_redirect", "title":"Visit fixture", "kind":"visit",
        "bonus_efhc":"0.02000000", "limit_per_user":1, "is_active":True, "meta":meta,
    })
    task_id = int(task["id"])
    bad_meta = {**meta, "automatic": {**meta["automatic"], "target_url": "ftp://example.org"}}
    with pytest.raises(WebsiteVisitActivationError):
        await admin_update_task(db_session, task_id, {"meta": bad_meta})
    await db_session.rollback()

    async def ticket_for(auth=context):
        rows, _ = await list_user_tasks(db_session, global_id=auth.global_id.value,
                                        after_id=task_id-1, limit=10, visit_context=auth)
        row = next(r for r in rows if r["task_id"] == task_id)
        return row["progress"]["website_visit"]["ticket"]

    async def claim(ticket, owner=gid, auth=context):
        return await claim_task_bonus(
            db_session, global_id=owner, task_id=task_id,
            idempotency_key=f"task-claim:G{owner:010d}:{task_id}",
            website_ticket=ticket, visit_context=auth,
        )

    async def redirect(ticket):
        body = urlencode({"ticket":ticket}).encode()
        async def receive():
            return {"type":"http.request","body":body,"more_body":False}
        request = Request({"type":"http","method":"POST","path":"/api/tasks/visit/redirect",
                           "headers":[(b"content-type",b"application/x-www-form-urlencoded")]}, receive)
        return await redirect_website_visit(request, db=db_session)

    async def state():
        return (await db_session.execute(text("""
            SELECT t.performed_count, count(s.id), coalesce(bool_or(s.paid),false)
            FROM efhc_core.tasks t LEFT JOIN efhc_core.task_submissions s
            ON s.task_id=t.id AND s.global_id=:gid WHERE t.id=:id GROUP BY t.performed_count
        """), {"gid":gid,"id":task_id})).one()

    first = await ticket_for()
    assert await state() == (0,0,False)
    landing = await open_website_visit()
    assert landing.status_code == 200 and landing.headers["cache-control"] == "no-store"
    assert b"location.hash" in landing.body and first.encode() not in landing.body
    assert await state() == (0,0,False)
    with pytest.raises(TasksError):
        await claim(first)  # explicit claim without observed server redirect must never pay
    await db_session.rollback()
    with pytest.raises(TasksError):
        await redirect("forged")
    await db_session.rollback()
    response = await redirect(first)
    assert response.status_code == 303 and response.headers["location"] == target
    assert response.headers["referrer-policy"] == "no-referrer"
    assert await state() == (0,1,False)
    with pytest.raises(TasksError):
        await redirect(first)
    await db_session.rollback()
    with pytest.raises(TasksError):
        await claim(first, owner=other, auth=foreign)
    await db_session.rollback()

    submission_id = (await db_session.execute(text(
        "SELECT id FROM efhc_core.task_submissions WHERE task_id=:id AND global_id=:gid"
    ), {"id":task_id,"gid":gid})).scalar_one()
    with pytest.raises(ValueError, match="canonical owner claim"):
        await moderate_submission_and_pay(db_session, submission_id=int(submission_id), approve=True,
                                          moderator_global_id=other, idempotency_key="not-owner-claim")
    await db_session.rollback()

    second = await ticket_for()
    assert second != first
    assert (await redirect(second)).headers["location"] == target
    with pytest.raises(TasksError):
        await redirect(first)  # older consumed ticket cannot overwrite the newer evidence
    await db_session.rollback()
    with pytest.raises(TasksError):
        await claim(first)
    await db_session.rollback()
    # Server configuration changed between the redirect and return; reissue, no credit.
    meta2 = {**meta,"automatic":{**meta["automatic"],"target_url":"https://example.org/other"}}
    await admin_update_task(db_session, task_id, {"meta":meta2})
    with pytest.raises(TasksError):
        await claim(second)
    await db_session.rollback()
    assert await state() == (0,1,False)
    third = await ticket_for()
    assert (await redirect(third)).headers["location"] == "https://example.org/other"
    result = await claim(third)
    assert result.ok and result.bonus_efhc == Decimal("0.02000000")
    assert result.user_bonus_balance == Decimal("0.02000000")
    assert (await claim(third)).detail == "already_paid"
    assert await state() == (1,1,True)
    assert await get_task_bonus_earned_total(db_session, global_id=gid) == Decimal("0.02000000")
    with pytest.raises(TasksError):
        await redirect(third)
    await db_session.rollback()

    # A signed attempt with an expired timestamp cannot redirect or credit.
    expired = create_jwt_token("website_visit_redirect", expires_delta=timedelta(seconds=-1),
                               extra={"aud":VISIT_AUDIENCE,"kind":"website_visit_redirect"})
    with pytest.raises(TasksError):
        await redirect(expired)
    await db_session.rollback()


@pytest.mark.asyncio
async def test_task_earnings_include_legacy_paid_rewards_once(db_session: AsyncSession) -> None:
    from app.services.transactions_service import (
        credit_user_bonus_from_bank,
    )

    gid = await _seed_owner(db_session, tg_id=916443010, total_kwh="0")
    foreign = await _seed_owner(db_session, tg_id=916443011, total_kwh="0")
    await db_session.commit()

    async def reward(owner, reason, amount, idk):
        return await credit_user_bonus_from_bank(
            db_session, global_id=owner, amount=Decimal(amount), reason=reason,
            idempotency_key=idk, meta={"task_id": 123, "submission_id": 456},
        )

    await reward(gid, "task_bonus", "0.05", "legacy-earnings-fixture")
    await reward(gid, "task_bonus:verified_visit_fixture", "0.02", "canonical-earnings-fixture")
    await reward(gid, "referral_bonus", "0.10", "other-earnings-fixture")
    await reward(foreign, "task_bonus", "0.07", "foreign-earnings-fixture")
    assert await get_task_bonus_earned_total(db_session, global_id=gid) == Decimal("0.07000000")
    assert await get_task_bonus_earned_total(db_session, global_id=foreign) == Decimal("0.07000000")
    await reward(gid, "task_bonus", "0.05", "legacy-earnings-fixture")
    await reward(gid, "task_bonus:verified_visit_fixture", "0.02", "canonical-earnings-fixture")
    assert await get_task_bonus_earned_total(db_session, global_id=gid) == Decimal("0.07000000")


@pytest.mark.parametrize("kind,target,event,parameter", [
    ("partner_webapp", "https://example.org/app?language=ru", "open_webapp", "efhc_attempt"),
    ("partner_bot", "https://t.me/example_fixture_bot", "start_bot", "start"),
])
@pytest.mark.asyncio
async def test_signed_partner_task_routes_credit_only_verified_single_attempt(
    db_session: AsyncSession, integration_session_factory, kind, target, event, parameter,
) -> None:
    import json
    from datetime import timedelta
    from urllib.parse import parse_qs, urlsplit

    from app.identity.auth_runtime_services import AuthSessionService
    from app.identity.nonfinancial_owner import NonFinancialReadOwner
    from app.identity.partner_task_attempt import (
        PartnerTaskActivationError,
        partner_signature_message,
    )
    from app.identity.types import GlobalId
    from app.lib.time import utcnow
    from app.routes.tasks_routes import (
        post_partner_task_callback,
        post_partner_task_start,
    )
    from app.schemas.tasks_api_schemas import PartnerTaskStartIn
    from app.services.tasks_service import (
        list_tasks_catalog,
        moderate_submission_and_pay,
        start_partner_task,
    )
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
    )
    from fastapi import Request, Response

    tg_base = 916447001 if kind == "partner_webapp" else 916447011
    gid = await _seed_owner(db_session, tg_id=tg_base, total_kwh="0")
    foreign_gid = await _seed_owner(db_session, tg_id=tg_base+1, total_kwh="0")
    unlinked_gid = await _seed_owner(db_session, tg_id=None, total_kwh="0")
    await db_session.commit()
    private_key = Ed25519PrivateKey.generate()
    forged_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes_raw().hex()
    config = {"template":{"id":kind}, "automatic":{"target_url":target, "action":event,
              "platform":"telegram" if kind == "partner_bot" else "web"}}
    payload = {"code":f"partner_fixture_{kind}", "title":"Partner fixture", "kind":kind,
               "bonus_efhc":"0.02000000", "limit_per_user":1, "is_active":True, "meta":config}
    with pytest.raises(PartnerTaskActivationError):
        await admin_create_task(db_session, payload)
    await db_session.rollback()
    draft = await admin_create_task(db_session, {**payload, "is_active":False})
    task_id = int(draft["id"])
    with pytest.raises(PartnerTaskActivationError):
        await admin_update_task(db_session, task_id, {"is_active":True})
    await db_session.rollback()
    meta = {**config, "partner_proof":{"partner_id":"fixture_partner","ed25519_public_key":public_key}}
    enabled = await admin_update_task(db_session, task_id, {"is_active":True, "meta":meta})
    assert enabled and enabled["is_active"]
    catalogue, _ = await list_tasks_catalog(db_session, after_id=task_id-1, limit=10)
    visible = [row for row in catalogue if row["id"] == task_id]
    assert len(visible) == 1 and "partner_proof" not in visible[0]["meta"]

    sessions = AuthSessionService(integration_session_factory)
    async def context_for(owner):
        identity = (await db_session.execute(text(
            "SELECT id FROM efhc_core.user_identities WHERE global_id=:gid"
        ), {"gid":owner})).scalar_one()
        await db_session.rollback()
        issued = await sessions.issue(global_id=GlobalId(owner), identity_id=int(identity), ttl=timedelta(hours=1))
        return await sessions.authenticate(issued.token)
    context = await context_for(gid)
    foreign = await context_for(foreign_gid)
    async def start(owner=gid, ctx=context):
        response = Response()
        result = await post_partner_task_start(PartnerTaskStartIn(task_id=task_id), response, db_session,
                                               NonFinancialReadOwner(owner, None), ctx)
        assert response.headers["cache-control"] == "no-store"
        return parse_qs(urlsplit(result.launch_url).query)[parameter][0]
    async def callback(token, *, partner_id="fixture_partner", actual_event=event, key=private_key,
                       timestamp=None, actor=str(tg_base), extra=None):
        ts = int(utcnow().timestamp()) if timestamp is None else timestamp
        signature = key.sign(partner_signature_message(token, partner_id, actual_event, ts, actor)).hex()
        payload = {"attempt":token,"partner_id":partner_id,"event":actual_event,"timestamp":ts,
                   "telegram_subject":actor,"signature":signature}
        payload.update(extra or {})
        data = json.dumps(payload).encode()
        async def receive():
            return {"type":"http.request","body":data,"more_body":False}
        request = Request({"type":"http","method":"POST","path":"/api/tasks/partner/callback",
                           "headers":[(b"content-type",b"application/json")]}, receive)
        return await post_partner_task_callback(request, Response(), db_session)
    async def denied(awaitable):
        with pytest.raises(TasksError):
            await awaitable
        await db_session.rollback()

    await denied(start(gid, foreign))
    await denied(start_partner_task(db_session, global_id=unlinked_gid, task_id=task_id))
    first = await start()
    assert await get_task_bonus_earned_total(db_session, global_id=gid) == 0
    await denied(claim_task_bonus(db_session, global_id=gid, task_id=task_id,
                                  idempotency_key=f"task-claim:G{gid:010d}:{task_id}"))
    await denied(callback(first, key=forged_key))
    await denied(callback(first, actor=str(tg_base+1)))  # forwarded token, legitimate partner signature but foreign actor
    foreign_attempt = await start(foreign_gid, foreign)
    await denied(callback(foreign_attempt, actor=str(tg_base)))  # own actor attempting another owner\'s token
    await denied(callback(first, partner_id="foreign_partner"))
    await denied(callback(first, actual_event="start_bot" if event == "open_webapp" else "open_webapp"))
    await denied(callback(first, timestamp=int(utcnow().timestamp())-3600))
    await denied(callback(first, extra={"global_id":str(foreign_gid), "amount":"10"}))
    sub_id = int(first.split("_",1)[0][1:])
    with pytest.raises(ValueError, match="signed partner confirmation"):
        await moderate_submission_and_pay(db_session, submission_id=sub_id, approve=True,
                                          moderator_global_id=foreign_gid, idempotency_key="partner-bypass")
    await db_session.rollback()
    second = await start()
    assert first != second
    await denied(callback(first))  # one pending attempt; previous nonce revoked
    await admin_update_task(db_session, task_id, {"is_active":False})
    await denied(callback(second))
    await admin_update_task(db_session, task_id, {"is_active":True, "bonus_efhc":"0.03000000"})
    await denied(callback(second))  # same key but changed server-owned reward/config
    third = await start()
    stamp = int(utcnow().timestamp())
    assert (await callback(third, timestamp=stamp)).detail == "ok"
    assert (await callback(third, timestamp=stamp)).detail == "already_paid"
    await denied(start())
    assert await get_task_bonus_earned_total(db_session, global_id=gid) == Decimal("0.03000000")
    assert await get_task_bonus_earned_total(db_session, global_id=foreign_gid) == 0
    rows, _ = await list_user_tasks(db_session, global_id=gid, after_id=task_id-1, limit=10)
    assert next(row for row in rows if row["task_id"] == task_id)["status"] == "claimed"
    record = (await db_session.execute(text("""
        SELECT t.performed_count, count(s.id), bool_and(s.paid), max(s.proof_text)
        FROM efhc_core.tasks t JOIN efhc_core.task_submissions s ON s.task_id=t.id
        WHERE t.id=:id AND s.global_id=:gid GROUP BY t.performed_count
    """), {"id":task_id,"gid":gid})).one()
    assert record[:3] == (1,1,True)
    assert third not in record[3] and str(tg_base) not in record[3]


@pytest.mark.asyncio
async def test_ad_task_activation_uses_exact_assigned_connected_provider(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.contracts.ads_task_policy import AdTaskActivationError
    from app.services.ads import ad_manager, config_service

    gid = await _seed_owner(db_session, tg_id=916447020, total_kwh="0")
    await db_session.commit()
    ready = SimpleNamespace(enabled=True, miniapp_enabled=True,
                            rewarded_enabled=True, is_configured=lambda: True)
    load_provider = AsyncMock(return_value=ready)
    monkeypatch.setattr(config_service, "load_provider_config", load_provider)
    meta = {"template":{"id":"rewarded_ad"}, "ads":{"daily_limit":20}}
    payload = {"code":"fixture_exact_ad", "title":"Ad fixture",
               "kind":"watch_ad", "bonus_efhc":"0.01000000",
               "limit_per_user":0, "is_active":True, "meta":meta}
    with pytest.raises(AdTaskActivationError):
        await admin_create_task(db_session, payload)
    await db_session.rollback()
    draft = await admin_create_task(db_session, {**payload, "is_active":False})
    task_id = int(draft["id"])
    with pytest.raises(AdTaskActivationError):
        await admin_update_task(db_session, task_id, {"is_active":True})
    await db_session.rollback()
    valid = {**meta, "ads":{**meta["ads"], "primary_provider":"adsgram"}}
    ready.enabled = False
    with pytest.raises(AdTaskActivationError):
        await admin_update_task(db_session, task_id, {"is_active":True, "meta":valid})
    await db_session.rollback()
    ready.enabled = True
    task = await admin_update_task(db_session, task_id, {"is_active":True, "meta":valid})
    assert task and task["is_active"]
    load_provider.assert_awaited_with(db_session, "adsgram")
    policy = await ad_manager._load_task_policy(db_session, payload["code"])
    configs = [SimpleNamespace(code="adsgram"), SimpleNamespace(code="monetag")]
    assert ad_manager._candidate_codes(configs, policy, test_mode=False) == ["adsgram"]
    assert policy.daily_limit == 20 and policy.fallback_enabled is False
    rows, _ = await list_user_tasks(db_session, global_id=gid, after_id=task_id-1, limit=10)
    row = next(row for row in rows if row["task_id"] == task_id)
    assert row["progress"]["ad_daily_limit"] == 20
    assert row["progress"]["ad_daily_rewarded"] == 0
    assert await get_task_bonus_earned_total(db_session, global_id=gid) == 0


@pytest.mark.asyncio
async def test_ad_provider_signed_delivery_replay_and_daily_quota(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real Monetag adapter, isolated PG, synthetic provider delivery only."""
    from app.contracts.ads_provider_contract import (
        ProviderRuntimeConfig,
    )
    from app.identity.nonfinancial_owner import NonFinancialReadOwner
    from app.routes import ads_routes
    from app.schemas.ads_schemas import (
        AdClientEventIn,
        AdSessionCreateIn,
    )
    from app.services.ads import ad_manager, config_service
    from app.services.ads.provider_registry import get_descriptor
    from fastapi import HTTPException, Request

    gid = await _seed_owner(
        db_session, tg_id=916447030, total_kwh="0",
    )
    foreign = await _seed_owner(
        db_session, tg_id=916447031, total_kwh="0",
    )
    await db_session.commit()
    descriptor = get_descriptor("monetag")
    secret = "synthetic-monetag-postback-fixture-not-live"
    config = ProviderRuntimeConfig(
        descriptor=descriptor, enabled=True, priority=1,
        miniapp_enabled=True, bot_enabled=False, rewarded_enabled=True,
        public={
            "rewarded_zone_id": "synthetic-fixture-zone",
            "sdk_src": "https://fixture.invalid/synthetic-sdk.js",
        },
        secret={"postback_secret": secret},
        countries_allow=(), countries_block=(),
        languages_allow=(), languages_block=(),
        verification_level=descriptor.verification_level,
        verification_mode=descriptor.verification_mode,
        health_status="healthy", moderation_status=None,
        last_success_at=None, last_error_at=None, last_error_code=None,
        source="synthetic_fixture",
    )
    provider = AsyncMock(return_value=config)
    monkeypatch.setattr(config_service, "load_provider_config", provider)
    monkeypatch.setattr(ad_manager, "load_provider_config", provider)
    monkeypatch.setattr(ads_routes, "load_provider_config", provider)
    monkeypatch.setattr(
        ad_manager, "load_all_provider_configs",
        AsyncMock(return_value=[config]),
    )
    monkeypatch.setattr(ad_manager.settings, "ADS_ENABLED", True)
    task = await admin_create_task(db_session, {
        "code": "fixture_signed_ad", "title": "Ad delivery fixture",
        "kind": "watch_ad", "bonus_efhc": "0.01000000",
        "limit_per_user": 0, "is_active": True,
        "meta": {
            "template": {"id": "rewarded_ad"},
            "ads": {"daily_limit": 1, "primary_provider": "monetag"},
        },
    })
    task_id = int(task["id"])
    request = Request({
        "type": "http", "method": "POST", "path": "/api/ads/session",
        "headers": [(b"x-app-language", b"en")],
    })
    owner = NonFinancialReadOwner(gid, 916447030)
    other = NonFinancialReadOwner(foreign, 916447031)
    body = AdSessionCreateIn(task_code="fixture_signed_ad")
    created = await ads_routes.ads_session_create(
        body, request, owner, db_session,
    )
    sid = created["session_id"]
    ymid = created["provider"]["public_config"]["ymid"]
    assert created["actual_provider"] == "monetag"
    assert created["fallback_count"] == 0
    assert secret not in str(created)
    client_completion = AdClientEventIn(
        payload={"ymid": ymid, "reward_event_type": "valued"},
    )
    with pytest.raises(HTTPException) as foreign_denied:
        await ads_routes.ads_session_client_complete(
            sid, client_completion, other, db_session,
        )
    assert foreign_denied.value.status_code == 403
    await db_session.rollback()
    await ads_routes.ads_session_shown(sid, owner, db_session)
    # Real level-B provider SDK completion is not a reward authority.
    result = await ads_routes.ads_session_client_complete(
        sid, client_completion, owner, db_session,
    )
    assert result["rewarded"] is False
    assert await get_task_bonus_earned_total(
        db_session, global_id=gid,
    ) == 0
    with pytest.raises(HTTPException) as invalid:
        await ads_routes.monetag_postback(
            ymid, efhc_token="wrong", reward_event_type="valued",
            db=db_session,
        )
    assert invalid.value.status_code == 403
    await db_session.rollback()
    with pytest.raises(HTTPException) as invalid_sig:
        await ads_routes.monetag_postback(
            sid + "." + "0" * 64, efhc_token=secret,
            reward_event_type="valued", db=db_session,
        )
    assert invalid_sig.value.status_code == 403
    await db_session.rollback()
    assert await get_task_bonus_earned_total(
        db_session, global_id=gid,
    ) == 0
    first = await ads_routes.monetag_postback(
        ymid, efhc_token=secret, reward_event_type="valued",
        db=db_session,
    )
    repeat = await ads_routes.monetag_postback(
        ymid, efhc_token=secret, reward_event_type="valued",
        db=db_session,
    )
    assert first["status"] == repeat["status"] == "rewarded"
    assert await get_task_bonus_earned_total(
        db_session, global_id=gid,
    ) == Decimal("0.01000000")
    assert await get_task_bonus_earned_total(
        db_session, global_id=foreign,
    ) == 0
    rows, _ = await list_user_tasks(
        db_session, global_id=gid, after_id=task_id-1, limit=10,
    )
    row = next(row for row in rows if row["task_id"] == task_id)
    assert row["status"] == "available"
    assert row["progress"]["ad_daily_rewarded"] == 1
    assert row["progress"]["ad_daily_limit"] == 1
    with pytest.raises(HTTPException) as quota:
        await ads_routes.ads_session_create(
            body, request, owner, db_session,
        )
    assert quota.value.status_code == 429
    await db_session.rollback()
    assert await get_task_bonus_earned_total(
        db_session, global_id=gid,
    ) == Decimal("0.01000000")
