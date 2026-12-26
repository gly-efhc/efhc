"""PostgreSQL qualification canonical owner цикла 1644."""

from __future__ import annotations

from decimal import Decimal

import pytest
from app.services.ranks_service import (
    get_leaderboard_page,
    get_user_rank_and_top,
    rebuild_rank_snapshot,
)
from app.services.tasks_service import (
    complete_task,
    confirm_ad_view_and_credit,
    list_available_tasks,
    list_task_bonus_log,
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
    from sqlalchemy import text
    from app.services.ranks_service import run_hourly_rank_update_if_due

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


# One-time OWNER-approved comparison. This branch must never be merged.
@pytest.mark.asyncio
async def test_rating_activ_one_time_load_matrix(db_session, capfd):
    import json
    import os
    from statistics import median
    from time import perf_counter

    if (os.environ.get("GITHUB_ACTIONS") != "true"
            or not os.environ.get("GITHUB_HEAD_REF", "").startswith("benchmark/0077-rating-activ")):
        pytest.skip("only the isolated OWNER benchmark PR")
    database = (await db_session.execute(text("SELECT current_database()"))).scalar_one()
    assert database == "efhc_regression_ci", "refuse any non-isolated database"
    await db_session.execute(text("SET LOCAL work_mem='4MB'"))
    version = (await db_session.execute(text("SELECT version()"))).scalar_one()
    queries = json.loads("{\"baseline\":\"WITH \\n\\nowner_scope AS (\\n    SELECT global_id,total_generated_kwh,exchanged_kwh_total,\\n           COALESCE(meta->>'temporal_energy_enabled','false')='true' AS temporal_enabled\\n    FROM pg_temp.users WHERE COALESCE(is_active,true)\\n), panel_scope AS (\\n    SELECT p.id,p.global_id,p.is_active,p.is_archived,p.activated_at,p.expires_at,p.archived_at,p.last_generated_at,p.generated_kwh,p.meta,u.temporal_enabled,\\n           COALESCE(p.meta->>'protectively_voided','false')='true' AS voided,\\n           CAST('2026-12-26 23:49:00+00' AS timestamptz) AS as_of,\\n           COALESCE((p.meta->'temporal_energy_anchor'->>'at')::timestamptz,\\n                    p.last_generated_at) AS anchor_at,\\n           COALESCE((p.meta->'temporal_energy_anchor'->>'kwh')::numeric,\\n                    p.generated_kwh) AS anchor_kwh\\n    FROM pg_temp.panels p JOIN owner_scope u USING(global_id)\\n), checked_panels AS (\\n    SELECT p.*,\\n           CASE\\n               WHEN voided OR (NOT is_active AND NOT is_archived)\\n                   THEN generated_kwh=0\\n               WHEN activated_at IS NULL OR expires_at IS NULL\\n                    OR last_generated_at IS NULL OR anchor_at IS NULL THEN false\\n               WHEN expires_at<=activated_at OR anchor_at<activated_at\\n                    OR anchor_at>last_generated_at OR last_generated_at>expires_at\\n                    OR last_generated_at>as_of OR anchor_kwh<0\\n                    OR anchor_kwh>generated_kwh\\n                    OR trunc(anchor_kwh,8)<>anchor_kwh THEN false\\n               WHEN NOT is_active AND is_archived\\n                    AND archived_at<expires_at THEN false\\n               WHEN NOT temporal_enabled AND NOT is_active\\n                    AND last_generated_at<expires_at THEN false\\n               ELSE true\\n           END AS baseline_valid\\n    FROM panel_scope p\\n), panel_totals AS (\\n    SELECT global_id,sum(generated_kwh) AS stored_panel_kwh,\\n           bool_and(baseline_valid) AS valid\\n    FROM checked_panels GROUP BY global_id\\n), projection_input AS (\\n    SELECT id,global_id,activated_at,anchor_at AS baseline_at,anchor_kwh AS baseline_kwh,\\n           generated_kwh AS stored_kwh, last_generated_at,\\n           LEAST(as_of,expires_at) AS end_at\\n    FROM checked_panels\\n    WHERE baseline_valid AND NOT voided AND (is_active OR is_archived)\\n      AND (is_active OR anchor_at<expires_at)\\n)\\n, \\ncapacity_cutover AS MATERIALIZED (\\n    SELECT COALESCE(\\n        (SELECT CAST(value AS timestamptz) FROM pg_temp.app_settings\\n         WHERE key='energy.vip_capacity_cutover_at'),CAST('infinity' AS timestamptz)\\n    ) AS at\\n), vip_owners AS MATERIALIZED (\\n    SELECT DISTINCT v.global_id FROM pg_temp.vip_periods v\\n    JOIN owner_scope u USING(global_id)\\n), capacity_candidates AS MATERIALIZED (\\n    SELECT p.global_id FROM panel_scope p\\n    JOIN vip_owners vo USING(global_id)\\n    CROSS JOIN capacity_cutover c\\n    WHERE EXISTS (SELECT 1 FROM pg_temp.vip_periods v\\n                  WHERE v.global_id=p.global_id AND v.vip_until>c.at)\\n    GROUP BY p.global_id\\n    HAVING count(*)+sum(jsonb_array_length(\\n        COALESCE(p.meta->'protective_events','[]'::jsonb)))>CAST(100 AS integer)\\n), capacity_lifecycles AS MATERIALIZED (\\n    SELECT p.global_id,p.id,p.activated_at AS start_at,p.expires_at AS end_at\\n    FROM panel_scope p JOIN capacity_candidates cc USING(global_id)\\n    WHERE NOT p.voided AND (p.is_active OR p.is_archived)\\n      AND p.expires_at>p.activated_at\\n      AND p.expires_at>(SELECT at FROM capacity_cutover)\\n    UNION ALL\\n    SELECT p.global_id,p.id,\\n        CAST(e->'previous_lifecycle'->>'activated_at' AS timestamptz),\\n        LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS timestamptz),\\n              CAST(e->>'at' AS timestamptz))\\n    FROM panel_scope p JOIN capacity_candidates cc USING(global_id)\\n    CROSS JOIN LATERAL jsonb_array_elements(\\n        COALESCE(p.meta->'protective_events','[]'::jsonb)) AS ev(e)\\n    WHERE e->>'op'='protective_deactivate'\\n      AND (COALESCE(e->'previous_lifecycle'->>'is_active','false')='true'\\n           OR COALESCE(e->'previous_lifecycle'->>'is_archived','false')='true')\\n      AND LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS timestamptz),\\n                CAST(e->>'at' AS timestamptz))>\\n          CAST(e->'previous_lifecycle'->>'activated_at' AS timestamptz)\\n      AND LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS timestamptz),\\n                CAST(e->>'at' AS timestamptz))>(SELECT at FROM capacity_cutover)\\n), capacity_events AS (\\n    SELECT global_id,GREATEST(start_at,(SELECT at FROM capacity_cutover)) AS at,1 AS delta\\n    FROM capacity_lifecycles\\n    UNION ALL\\n    SELECT global_id,end_at,-1 FROM capacity_lifecycles\\n), capacity_running AS (\\n    SELECT global_id,sum(sum(delta)) OVER (PARTITION BY global_id ORDER BY at) AS active\\n    FROM capacity_events GROUP BY global_id,at\\n), capacity_owners AS MATERIALIZED (\\n    SELECT global_id FROM capacity_running GROUP BY global_id\\n    HAVING max(active)>CAST(100 AS integer)\\n), capacity_lifecycle_groups AS MATERIALIZED (\\n    SELECT l.global_id,\\n           array_agg(l.id ORDER BY l.start_at,l.id,l.end_at) AS ids,\\n           array_agg(l.start_at ORDER BY l.start_at,l.id,l.end_at) AS starts,\\n           array_agg(l.end_at ORDER BY l.start_at,l.id,l.end_at) AS ends\\n    FROM capacity_lifecycles l JOIN capacity_owners co USING(global_id)\\n    GROUP BY l.global_id\\n)\\n,\\nprojection_durations AS MATERIALIZED (\\n    SELECT p.*,\\n           extract(epoch FROM (p.end_at-p.baseline_at))*1000000 AS elapsed_us,\\n           CASE WHEN vo.global_id IS NULL THEN 0 ELSE COALESCE((\\n               SELECT v.prefix_us + extract(epoch FROM\\n                   (LEAST(p.end_at,v.vip_until)-v.vip_from))*1000000\\n               FROM pg_temp.vip_periods v\\n               WHERE v.global_id=p.global_id AND v.vip_from<=p.end_at\\n               ORDER BY v.vip_from DESC LIMIT 1\\n           ),0) - COALESCE((\\n               SELECT v.prefix_us + extract(epoch FROM\\n                   (LEAST(p.baseline_at,v.vip_until)-v.vip_from))*1000000\\n               FROM pg_temp.vip_periods v\\n               WHERE v.global_id=p.global_id AND v.vip_from<=p.baseline_at\\n               ORDER BY v.vip_from DESC LIMIT 1\\n           ),0) - CASE WHEN co.global_id IS NULL OR p.end_at<=c.at THEN 0\\n           ELSE COALESCE((\\n               SELECT sum(GREATEST(0,extract(epoch FROM (\\n                   LEAST(p.end_at,v.vip_until,\\n                       earlier.ends[CAST(100 AS integer)*\\n                           LEAST(COALESCE(v.nft_count,1),CAST(10 AS integer))])\\n                   - GREATEST(p.baseline_at,v.vip_from,c.at)\\n               ))*1000000))\\n               FROM pg_temp.vip_periods v\\n               WHERE v.global_id=p.global_id AND v.vip_from<p.end_at\\n                 AND v.vip_until>GREATEST(p.baseline_at,c.at)\\n                 AND earlier.ends[CAST(100 AS integer)*\\n                     LEAST(COALESCE(v.nft_count,1),CAST(10 AS integer))]\\n                     IS NOT NULL\\n           ),0) END END AS vip_us\\n    FROM projection_input p\\n    CROSS JOIN capacity_cutover c\\n    LEFT JOIN vip_owners vo USING(global_id)\\n    LEFT JOIN capacity_owners co USING(global_id)\\n    LEFT JOIN capacity_lifecycle_groups life USING(global_id)\\n    LEFT JOIN LATERAL (\\n        SELECT array_agg(l.end_at ORDER BY l.end_at DESC) AS ends\\n        FROM unnest(life.ids,life.starts,life.ends) AS l(id,start_at,end_at)\\n        WHERE co.global_id IS NOT NULL AND p.end_at>c.at\\n          AND (l.start_at,l.id)<(p.activated_at,p.id)\\n          AND l.end_at>GREATEST(p.baseline_at,c.at)\\n    ) earlier ON true\\n), projection_amounts AS (\\n    SELECT d.*, elapsed_us*CAST(692 AS numeric)\\n                  + vip_us*(CAST(741 AS numeric)-CAST(692 AS numeric))\\n                  AS numerator\\n    FROM projection_durations d\\n), projection_result AS (\\n    SELECT a.*,\\n           baseline_kwh + trunc(numerator/1000000)/100000000 AS kwh,\\n           mod(numerator,1000000) AS remainder\\n    FROM projection_amounts a\\n)\\n, projected_tail AS (\\n    SELECT global_id,sum(kwh-stored_kwh) AS additional_kwh,\\n           bool_and(kwh>=stored_kwh AND vip_us>=0 AND vip_us<=elapsed_us\\n                    AND remainder>=0 AND remainder<1000000) AS valid\\n    FROM projection_result GROUP BY global_id\\n), qualified AS (\\n    SELECT u.global_id,u.total_generated_kwh+COALESCE(t.additional_kwh,0) AS score,\\n           COALESCE(p.valid,true) AND COALESCE(t.valid,true)\\n             AND u.total_generated_kwh=COALESCE(p.stored_panel_kwh,0)\\n             AND u.exchanged_kwh_total>=0 AND u.total_generated_kwh>=0 AS valid\\n    FROM owner_scope u LEFT JOIN panel_totals p USING(global_id)\\n    LEFT JOIN projected_tail t USING(global_id)\\n), guard AS (\\n    SELECT COALESCE(bool_and(valid),true) AS valid FROM qualified\\n), scores AS (\\n    SELECT global_id,score FROM qualified\\n), ranked AS (\\n    SELECT global_id,score,DENSE_RANK() OVER (ORDER BY score DESC) AS rank_position\\n    FROM scores\\n)\\n\",\"filter\":\"WITH \\n\\nowner_scope AS (\\n    SELECT global_id,total_generated_kwh,exchanged_kwh_total,\\n           COALESCE(meta->>'temporal_energy_enabled','false')='true' AS temporal_enabled\\n    FROM pg_temp.users u WHERE EXISTS (SELECT 1 FROM pg_temp.panels hp WHERE hp.global_id=u.global_id AND hp.activated_at IS NOT NULL AND hp.activated_at<=CAST('2026-12-26 23:49:00+00' AS timestamptz))\\n), panel_scope AS (\\n    SELECT p.id,p.global_id,p.is_active,p.is_archived,p.activated_at,p.expires_at,p.archived_at,p.last_generated_at,p.generated_kwh,p.meta,u.temporal_enabled,\\n           COALESCE(p.meta->>'protectively_voided','false')='true' AS voided,\\n           CAST('2026-12-26 23:49:00+00' AS timestamptz) AS as_of,\\n           COALESCE((p.meta->'temporal_energy_anchor'->>'at')::timestamptz,\\n                    p.last_generated_at) AS anchor_at,\\n           COALESCE((p.meta->'temporal_energy_anchor'->>'kwh')::numeric,\\n                    p.generated_kwh) AS anchor_kwh\\n    FROM pg_temp.panels p JOIN owner_scope u USING(global_id)\\n), checked_panels AS (\\n    SELECT p.*,\\n           CASE\\n               WHEN voided OR (NOT is_active AND NOT is_archived)\\n                   THEN generated_kwh=0\\n               WHEN activated_at IS NULL OR expires_at IS NULL\\n                    OR last_generated_at IS NULL OR anchor_at IS NULL THEN false\\n               WHEN expires_at<=activated_at OR anchor_at<activated_at\\n                    OR anchor_at>last_generated_at OR last_generated_at>expires_at\\n                    OR last_generated_at>as_of OR anchor_kwh<0\\n                    OR anchor_kwh>generated_kwh\\n                    OR trunc(anchor_kwh,8)<>anchor_kwh THEN false\\n               WHEN NOT is_active AND is_archived\\n                    AND archived_at<expires_at THEN false\\n               WHEN NOT temporal_enabled AND NOT is_active\\n                    AND last_generated_at<expires_at THEN false\\n               ELSE true\\n           END AS baseline_valid\\n    FROM panel_scope p\\n), panel_totals AS (\\n    SELECT global_id,sum(generated_kwh) AS stored_panel_kwh,\\n           bool_and(baseline_valid) AS valid\\n    FROM checked_panels GROUP BY global_id\\n), projection_input AS (\\n    SELECT id,global_id,activated_at,anchor_at AS baseline_at,anchor_kwh AS baseline_kwh,\\n           generated_kwh AS stored_kwh, last_generated_at,\\n           LEAST(as_of,expires_at) AS end_at\\n    FROM checked_panels\\n    WHERE baseline_valid AND NOT voided AND (is_active OR is_archived)\\n      AND (is_active OR anchor_at<expires_at)\\n)\\n, \\ncapacity_cutover AS MATERIALIZED (\\n    SELECT COALESCE(\\n        (SELECT CAST(value AS timestamptz) FROM pg_temp.app_settings\\n         WHERE key='energy.vip_capacity_cutover_at'),CAST('infinity' AS timestamptz)\\n    ) AS at\\n), vip_owners AS MATERIALIZED (\\n    SELECT DISTINCT v.global_id FROM pg_temp.vip_periods v\\n    JOIN owner_scope u USING(global_id)\\n), capacity_candidates AS MATERIALIZED (\\n    SELECT p.global_id FROM panel_scope p\\n    JOIN vip_owners vo USING(global_id)\\n    CROSS JOIN capacity_cutover c\\n    WHERE EXISTS (SELECT 1 FROM pg_temp.vip_periods v\\n                  WHERE v.global_id=p.global_id AND v.vip_until>c.at)\\n    GROUP BY p.global_id\\n    HAVING count(*)+sum(jsonb_array_length(\\n        COALESCE(p.meta->'protective_events','[]'::jsonb)))>CAST(100 AS integer)\\n), capacity_lifecycles AS MATERIALIZED (\\n    SELECT p.global_id,p.id,p.activated_at AS start_at,p.expires_at AS end_at\\n    FROM panel_scope p JOIN capacity_candidates cc USING(global_id)\\n    WHERE NOT p.voided AND (p.is_active OR p.is_archived)\\n      AND p.expires_at>p.activated_at\\n      AND p.expires_at>(SELECT at FROM capacity_cutover)\\n    UNION ALL\\n    SELECT p.global_id,p.id,\\n        CAST(e->'previous_lifecycle'->>'activated_at' AS timestamptz),\\n        LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS timestamptz),\\n              CAST(e->>'at' AS timestamptz))\\n    FROM panel_scope p JOIN capacity_candidates cc USING(global_id)\\n    CROSS JOIN LATERAL jsonb_array_elements(\\n        COALESCE(p.meta->'protective_events','[]'::jsonb)) AS ev(e)\\n    WHERE e->>'op'='protective_deactivate'\\n      AND (COALESCE(e->'previous_lifecycle'->>'is_active','false')='true'\\n           OR COALESCE(e->'previous_lifecycle'->>'is_archived','false')='true')\\n      AND LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS timestamptz),\\n                CAST(e->>'at' AS timestamptz))>\\n          CAST(e->'previous_lifecycle'->>'activated_at' AS timestamptz)\\n      AND LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS timestamptz),\\n                CAST(e->>'at' AS timestamptz))>(SELECT at FROM capacity_cutover)\\n), capacity_events AS (\\n    SELECT global_id,GREATEST(start_at,(SELECT at FROM capacity_cutover)) AS at,1 AS delta\\n    FROM capacity_lifecycles\\n    UNION ALL\\n    SELECT global_id,end_at,-1 FROM capacity_lifecycles\\n), capacity_running AS (\\n    SELECT global_id,sum(sum(delta)) OVER (PARTITION BY global_id ORDER BY at) AS active\\n    FROM capacity_events GROUP BY global_id,at\\n), capacity_owners AS MATERIALIZED (\\n    SELECT global_id FROM capacity_running GROUP BY global_id\\n    HAVING max(active)>CAST(100 AS integer)\\n), capacity_lifecycle_groups AS MATERIALIZED (\\n    SELECT l.global_id,\\n           array_agg(l.id ORDER BY l.start_at,l.id,l.end_at) AS ids,\\n           array_agg(l.start_at ORDER BY l.start_at,l.id,l.end_at) AS starts,\\n           array_agg(l.end_at ORDER BY l.start_at,l.id,l.end_at) AS ends\\n    FROM capacity_lifecycles l JOIN capacity_owners co USING(global_id)\\n    GROUP BY l.global_id\\n)\\n,\\nprojection_durations AS MATERIALIZED (\\n    SELECT p.*,\\n           extract(epoch FROM (p.end_at-p.baseline_at))*1000000 AS elapsed_us,\\n           CASE WHEN vo.global_id IS NULL THEN 0 ELSE COALESCE((\\n               SELECT v.prefix_us + extract(epoch FROM\\n                   (LEAST(p.end_at,v.vip_until)-v.vip_from))*1000000\\n               FROM pg_temp.vip_periods v\\n               WHERE v.global_id=p.global_id AND v.vip_from<=p.end_at\\n               ORDER BY v.vip_from DESC LIMIT 1\\n           ),0) - COALESCE((\\n               SELECT v.prefix_us + extract(epoch FROM\\n                   (LEAST(p.baseline_at,v.vip_until)-v.vip_from))*1000000\\n               FROM pg_temp.vip_periods v\\n               WHERE v.global_id=p.global_id AND v.vip_from<=p.baseline_at\\n               ORDER BY v.vip_from DESC LIMIT 1\\n           ),0) - CASE WHEN co.global_id IS NULL OR p.end_at<=c.at THEN 0\\n           ELSE COALESCE((\\n               SELECT sum(GREATEST(0,extract(epoch FROM (\\n                   LEAST(p.end_at,v.vip_until,\\n                       earlier.ends[CAST(100 AS integer)*\\n                           LEAST(COALESCE(v.nft_count,1),CAST(10 AS integer))])\\n                   - GREATEST(p.baseline_at,v.vip_from,c.at)\\n               ))*1000000))\\n               FROM pg_temp.vip_periods v\\n               WHERE v.global_id=p.global_id AND v.vip_from<p.end_at\\n                 AND v.vip_until>GREATEST(p.baseline_at,c.at)\\n                 AND earlier.ends[CAST(100 AS integer)*\\n                     LEAST(COALESCE(v.nft_count,1),CAST(10 AS integer))]\\n                     IS NOT NULL\\n           ),0) END END AS vip_us\\n    FROM projection_input p\\n    CROSS JOIN capacity_cutover c\\n    LEFT JOIN vip_owners vo USING(global_id)\\n    LEFT JOIN capacity_owners co USING(global_id)\\n    LEFT JOIN capacity_lifecycle_groups life USING(global_id)\\n    LEFT JOIN LATERAL (\\n        SELECT array_agg(l.end_at ORDER BY l.end_at DESC) AS ends\\n        FROM unnest(life.ids,life.starts,life.ends) AS l(id,start_at,end_at)\\n        WHERE co.global_id IS NOT NULL AND p.end_at>c.at\\n          AND (l.start_at,l.id)<(p.activated_at,p.id)\\n          AND l.end_at>GREATEST(p.baseline_at,c.at)\\n    ) earlier ON true\\n), projection_amounts AS (\\n    SELECT d.*, elapsed_us*CAST(692 AS numeric)\\n                  + vip_us*(CAST(741 AS numeric)-CAST(692 AS numeric))\\n                  AS numerator\\n    FROM projection_durations d\\n), projection_result AS (\\n    SELECT a.*,\\n           baseline_kwh + trunc(numerator/1000000)/100000000 AS kwh,\\n           mod(numerator,1000000) AS remainder\\n    FROM projection_amounts a\\n)\\n, projected_tail AS (\\n    SELECT global_id,sum(kwh-stored_kwh) AS additional_kwh,\\n           bool_and(kwh>=stored_kwh AND vip_us>=0 AND vip_us<=elapsed_us\\n                    AND remainder>=0 AND remainder<1000000) AS valid\\n    FROM projection_result GROUP BY global_id\\n), qualified AS (\\n    SELECT u.global_id,u.total_generated_kwh+COALESCE(t.additional_kwh,0) AS score,\\n           COALESCE(p.valid,true) AND COALESCE(t.valid,true)\\n             AND u.total_generated_kwh=COALESCE(p.stored_panel_kwh,0)\\n             AND u.exchanged_kwh_total>=0 AND u.total_generated_kwh>=0 AS valid\\n    FROM owner_scope u LEFT JOIN panel_totals p USING(global_id)\\n    LEFT JOIN projected_tail t USING(global_id)\\n), guard AS (\\n    SELECT COALESCE(bool_and(valid),true) AS valid FROM qualified\\n), scores AS (\\n    SELECT global_id,score FROM qualified\\n), ranked AS (\\n    SELECT global_id,score,DENSE_RANK() OVER (ORDER BY score DESC) AS rank_position\\n    FROM scores\\n)\\n\",\"narrow\":\"WITH \\n\\nowner_scope AS (\\n    SELECT global_id,total_generated_kwh,exchanged_kwh_total,\\n           COALESCE(meta->>'temporal_energy_enabled','false')='true' AS temporal_enabled\\n    FROM pg_temp.users u WHERE EXISTS (SELECT 1 FROM pg_temp.panels hp WHERE hp.global_id=u.global_id AND hp.activated_at IS NOT NULL AND hp.activated_at<=CAST('2026-12-26 23:49:00+00' AS timestamptz))\\n), panel_scope AS (\\n    SELECT p.id,p.global_id,p.is_active,p.is_archived,p.activated_at,p.expires_at,p.archived_at,p.last_generated_at,p.generated_kwh,COALESCE(p.meta->'protective_events','[]'::jsonb) AS protective_events,u.temporal_enabled,\\n           COALESCE(p.meta->>'protectively_voided','false')='true' AS voided,\\n           CAST('2026-12-26 23:49:00+00' AS timestamptz) AS as_of,\\n           COALESCE((p.meta->'temporal_energy_anchor'->>'at')::timestamptz,\\n                    p.last_generated_at) AS anchor_at,\\n           COALESCE((p.meta->'temporal_energy_anchor'->>'kwh')::numeric,\\n                    p.generated_kwh) AS anchor_kwh\\n    FROM pg_temp.panels p JOIN owner_scope u USING(global_id)\\n), checked_panels AS (\\n    SELECT p.*,\\n           CASE\\n               WHEN voided OR (NOT is_active AND NOT is_archived)\\n                   THEN generated_kwh=0\\n               WHEN activated_at IS NULL OR expires_at IS NULL\\n                    OR last_generated_at IS NULL OR anchor_at IS NULL THEN false\\n               WHEN expires_at<=activated_at OR anchor_at<activated_at\\n                    OR anchor_at>last_generated_at OR last_generated_at>expires_at\\n                    OR last_generated_at>as_of OR anchor_kwh<0\\n                    OR anchor_kwh>generated_kwh\\n                    OR trunc(anchor_kwh,8)<>anchor_kwh THEN false\\n               WHEN NOT is_active AND is_archived\\n                    AND archived_at<expires_at THEN false\\n               WHEN NOT temporal_enabled AND NOT is_active\\n                    AND last_generated_at<expires_at THEN false\\n               ELSE true\\n           END AS baseline_valid\\n    FROM panel_scope p\\n), panel_totals AS (\\n    SELECT global_id,sum(generated_kwh) AS stored_panel_kwh,\\n           bool_and(baseline_valid) AS valid\\n    FROM checked_panels GROUP BY global_id\\n), projection_input AS (\\n    SELECT id,global_id,activated_at,anchor_at AS baseline_at,anchor_kwh AS baseline_kwh,\\n           generated_kwh AS stored_kwh, last_generated_at,\\n           LEAST(as_of,expires_at) AS end_at\\n    FROM checked_panels\\n    WHERE baseline_valid AND NOT voided AND (is_active OR is_archived)\\n      AND (is_active OR anchor_at<expires_at)\\n)\\n, \\ncapacity_cutover AS MATERIALIZED (\\n    SELECT COALESCE(\\n        (SELECT CAST(value AS timestamptz) FROM pg_temp.app_settings\\n         WHERE key='energy.vip_capacity_cutover_at'),CAST('infinity' AS timestamptz)\\n    ) AS at\\n), vip_owners AS MATERIALIZED (\\n    SELECT DISTINCT v.global_id FROM pg_temp.vip_periods v\\n    JOIN owner_scope u USING(global_id)\\n), capacity_candidates AS MATERIALIZED (\\n    SELECT p.global_id FROM panel_scope p\\n    JOIN vip_owners vo USING(global_id)\\n    CROSS JOIN capacity_cutover c\\n    WHERE EXISTS (SELECT 1 FROM pg_temp.vip_periods v\\n                  WHERE v.global_id=p.global_id AND v.vip_until>c.at)\\n    GROUP BY p.global_id\\n    HAVING count(*)+sum(jsonb_array_length(\\n        p.protective_events))>CAST(100 AS integer)\\n), capacity_lifecycles AS MATERIALIZED (\\n    SELECT p.global_id,p.id,p.activated_at AS start_at,p.expires_at AS end_at\\n    FROM panel_scope p JOIN capacity_candidates cc USING(global_id)\\n    WHERE NOT p.voided AND (p.is_active OR p.is_archived)\\n      AND p.expires_at>p.activated_at\\n      AND p.expires_at>(SELECT at FROM capacity_cutover)\\n    UNION ALL\\n    SELECT p.global_id,p.id,\\n        CAST(e->'previous_lifecycle'->>'activated_at' AS timestamptz),\\n        LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS timestamptz),\\n              CAST(e->>'at' AS timestamptz))\\n    FROM panel_scope p JOIN capacity_candidates cc USING(global_id)\\n    CROSS JOIN LATERAL jsonb_array_elements(\\n        p.protective_events) AS ev(e)\\n    WHERE e->>'op'='protective_deactivate'\\n      AND (COALESCE(e->'previous_lifecycle'->>'is_active','false')='true'\\n           OR COALESCE(e->'previous_lifecycle'->>'is_archived','false')='true')\\n      AND LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS timestamptz),\\n                CAST(e->>'at' AS timestamptz))>\\n          CAST(e->'previous_lifecycle'->>'activated_at' AS timestamptz)\\n      AND LEAST(CAST(e->'previous_lifecycle'->>'expires_at' AS timestamptz),\\n                CAST(e->>'at' AS timestamptz))>(SELECT at FROM capacity_cutover)\\n), capacity_events AS (\\n    SELECT global_id,GREATEST(start_at,(SELECT at FROM capacity_cutover)) AS at,1 AS delta\\n    FROM capacity_lifecycles\\n    UNION ALL\\n    SELECT global_id,end_at,-1 FROM capacity_lifecycles\\n), capacity_running AS (\\n    SELECT global_id,sum(sum(delta)) OVER (PARTITION BY global_id ORDER BY at) AS active\\n    FROM capacity_events GROUP BY global_id,at\\n), capacity_owners AS MATERIALIZED (\\n    SELECT global_id FROM capacity_running GROUP BY global_id\\n    HAVING max(active)>CAST(100 AS integer)\\n), capacity_lifecycle_groups AS MATERIALIZED (\\n    SELECT l.global_id,\\n           array_agg(l.id ORDER BY l.start_at,l.id,l.end_at) AS ids,\\n           array_agg(l.start_at ORDER BY l.start_at,l.id,l.end_at) AS starts,\\n           array_agg(l.end_at ORDER BY l.start_at,l.id,l.end_at) AS ends\\n    FROM capacity_lifecycles l JOIN capacity_owners co USING(global_id)\\n    GROUP BY l.global_id\\n)\\n,\\nprojection_durations AS MATERIALIZED (\\n    SELECT p.*,\\n           extract(epoch FROM (p.end_at-p.baseline_at))*1000000 AS elapsed_us,\\n           CASE WHEN vo.global_id IS NULL THEN 0 ELSE COALESCE((\\n               SELECT v.prefix_us + extract(epoch FROM\\n                   (LEAST(p.end_at,v.vip_until)-v.vip_from))*1000000\\n               FROM pg_temp.vip_periods v\\n               WHERE v.global_id=p.global_id AND v.vip_from<=p.end_at\\n               ORDER BY v.vip_from DESC LIMIT 1\\n           ),0) - COALESCE((\\n               SELECT v.prefix_us + extract(epoch FROM\\n                   (LEAST(p.baseline_at,v.vip_until)-v.vip_from))*1000000\\n               FROM pg_temp.vip_periods v\\n               WHERE v.global_id=p.global_id AND v.vip_from<=p.baseline_at\\n               ORDER BY v.vip_from DESC LIMIT 1\\n           ),0) - CASE WHEN co.global_id IS NULL OR p.end_at<=c.at THEN 0\\n           ELSE COALESCE((\\n               SELECT sum(GREATEST(0,extract(epoch FROM (\\n                   LEAST(p.end_at,v.vip_until,\\n                       earlier.ends[CAST(100 AS integer)*\\n                           LEAST(COALESCE(v.nft_count,1),CAST(10 AS integer))])\\n                   - GREATEST(p.baseline_at,v.vip_from,c.at)\\n               ))*1000000))\\n               FROM pg_temp.vip_periods v\\n               WHERE v.global_id=p.global_id AND v.vip_from<p.end_at\\n                 AND v.vip_until>GREATEST(p.baseline_at,c.at)\\n                 AND earlier.ends[CAST(100 AS integer)*\\n                     LEAST(COALESCE(v.nft_count,1),CAST(10 AS integer))]\\n                     IS NOT NULL\\n           ),0) END END AS vip_us\\n    FROM projection_input p\\n    CROSS JOIN capacity_cutover c\\n    LEFT JOIN vip_owners vo USING(global_id)\\n    LEFT JOIN capacity_owners co USING(global_id)\\n    LEFT JOIN capacity_lifecycle_groups life USING(global_id)\\n    LEFT JOIN LATERAL (\\n        SELECT array_agg(l.end_at ORDER BY l.end_at DESC) AS ends\\n        FROM unnest(life.ids,life.starts,life.ends) AS l(id,start_at,end_at)\\n        WHERE co.global_id IS NOT NULL AND p.end_at>c.at\\n          AND (l.start_at,l.id)<(p.activated_at,p.id)\\n          AND l.end_at>GREATEST(p.baseline_at,c.at)\\n    ) earlier ON true\\n), projection_amounts AS (\\n    SELECT d.*, elapsed_us*CAST(692 AS numeric)\\n                  + vip_us*(CAST(741 AS numeric)-CAST(692 AS numeric))\\n                  AS numerator\\n    FROM projection_durations d\\n), projection_result AS (\\n    SELECT a.*,\\n           baseline_kwh + trunc(numerator/1000000)/100000000 AS kwh,\\n           mod(numerator,1000000) AS remainder\\n    FROM projection_amounts a\\n)\\n, projected_tail AS (\\n    SELECT global_id,sum(kwh-stored_kwh) AS additional_kwh,\\n           bool_and(kwh>=stored_kwh AND vip_us>=0 AND vip_us<=elapsed_us\\n                    AND remainder>=0 AND remainder<1000000) AS valid\\n    FROM projection_result GROUP BY global_id\\n), qualified AS (\\n    SELECT u.global_id,u.total_generated_kwh+COALESCE(t.additional_kwh,0) AS score,\\n           COALESCE(p.valid,true) AND COALESCE(t.valid,true)\\n             AND u.total_generated_kwh=COALESCE(p.stored_panel_kwh,0)\\n             AND u.exchanged_kwh_total>=0 AND u.total_generated_kwh>=0 AS valid\\n    FROM owner_scope u LEFT JOIN panel_totals p USING(global_id)\\n    LEFT JOIN projected_tail t USING(global_id)\\n), guard AS (\\n    SELECT COALESCE(bool_and(valid),true) AS valid FROM qualified\\n), scores AS (\\n    SELECT global_id,score FROM qualified\\n), ranked AS (\\n    SELECT global_id,score,DENSE_RANK() OVER (ORDER BY score DESC) AS rank_position\\n    FROM scores\\n)\\n\"}")
    ddl = [
        "CREATE TEMP TABLE users (global_id bigint PRIMARY KEY, is_active boolean NOT NULL, total_generated_kwh numeric(28,8) NOT NULL, exchanged_kwh_total numeric(28,8) NOT NULL, meta jsonb NOT NULL)",
        "CREATE TEMP TABLE panels (id bigint PRIMARY KEY, global_id bigint NOT NULL, is_active boolean NOT NULL, is_archived boolean NOT NULL, activated_at timestamptz, expires_at timestamptz, archived_at timestamptz, last_generated_at timestamptz, generated_kwh numeric(28,8) NOT NULL, meta jsonb NOT NULL)",
        "CREATE INDEX bench_panels_activated ON panels (global_id,activated_at)",
        "CREATE INDEX bench_panels_global ON panels (global_id)",
        "CREATE INDEX bench_user_active ON users (is_active)",
        "CREATE TEMP TABLE vip_periods (global_id bigint NOT NULL, vip_from timestamptz NOT NULL, vip_until timestamptz NOT NULL, prefix_us bigint NOT NULL, nft_count integer, PRIMARY KEY(global_id,vip_from))",
        "CREATE TEMP TABLE app_settings (key text PRIMARY KEY, value text)",
        "INSERT INTO app_settings VALUES ('energy.vip_capacity_cutover_at','2026-11-20 00:00:00+00')",
    ]
    for stmt in ddl:
        await db_session.execute(text(stmt))
    def emit(tag, value):
        with capfd.disabled():
            print(tag + " " + json.dumps(value, ensure_ascii=True, separators=(",",":"), default=str), flush=True)
    emit("EFHC_RATING_BENCH_ENV", {"version":version,"work_mem":"4MB","db":database,
         "boundary":"2026-12-26T23:49:00Z","scope":"temporary tables; native scoring SQL, read-only queries; no production; no CPU measurement; parallel temp scan unavailable",
         "distribution":"20% expired fully settled; approximately 0.1% 100 panels and 0.01% 1000 panels (minimum one each when enough users); others one active; VIP one or two NFT on deterministic seventh owners; meta ~322 bytes"})
    rows_out = []
    for size in (10_000,100_000,1_000_000):
        for percentage in (1,5,10,25,50,100):
            eligible = size * percentage // 100
            await db_session.execute(text("TRUNCATE pg_temp.users,pg_temp.panels,pg_temp.vip_periods"))
            await db_session.execute(text("""
                INSERT INTO pg_temp.users
                SELECT g,true,CASE WHEN g<=:eligible AND g%5=0 THEN 10 ELSE 0 END,0,
                jsonb_build_object('temporal_energy_enabled',true)
                FROM generate_series(1,:size) g
            """), {"size":size,"eligible":eligible})
            await db_session.execute(text("""
                WITH fixture AS (
                    SELECT g, g%5=0 AS archived,
                    CASE WHEN g%5=0 THEN 1 WHEN g%10000=1 THEN 1000 WHEN g%1000=2 THEN 100 ELSE 1 END AS np
                    FROM generate_series(1,:eligible) g
                ), rows AS (
                    SELECT g,archived,n,
                    CASE WHEN archived THEN timestamptz '2026-06-28 23:49:00+00' ELSE timestamptz '2026-11-26 23:49:00+00' END AS started,
                    CASE WHEN archived THEN timestamptz '2026-12-25 23:49:00+00' ELSE timestamptz '2027-05-25 23:49:00+00' END AS ended
                    FROM fixture CROSS JOIN LATERAL generate_series(1,np) n
                )
                INSERT INTO pg_temp.panels
                SELECT g::bigint*1001+n,g,NOT archived,archived,started,ended,
                    CASE WHEN archived THEN ended ELSE NULL END,
                    CASE WHEN archived THEN ended ELSE started END,
                    CASE WHEN archived THEN 10 ELSE 0 END,
                    jsonb_build_object('temporal_energy_anchor',jsonb_build_object(
                         'at',CASE WHEN archived THEN ended ELSE started END,
                         'kwh',CASE WHEN archived THEN 10 ELSE 0 END),
                         'benchmark_payload',repeat(md5(g::text||':'||n::text),7))
                FROM rows
            """), {"eligible":eligible})
            await db_session.execute(text("""
                INSERT INTO pg_temp.vip_periods
                SELECT g,timestamptz '2026-12-01 00:00:00+00',timestamptz '2026-12-26 23:49:00+00',0,
                    CASE WHEN g%2=0 THEN 2 ELSE 1 END
                FROM generate_series(1,:eligible) g WHERE g%7=1
            """), {"eligible":eligible})
            for table in ("users","panels","vip_periods"):
                await db_session.execute(text("ANALYZE pg_temp."+table))
            panels = (await db_session.execute(text("SELECT count(*) FROM pg_temp.panels"))).scalar_one()
            avg_meta = (await db_session.execute(text("SELECT avg(pg_column_size(meta))::numeric(10,2) FROM pg_temp.panels"))).scalar_one()
            emit("EFHC_RATING_BENCH_SCENARIO", {"size":size,"activ_pct":percentage,"eligible":eligible,"panels":panels,"avg_panel_meta_bytes":avg_meta})
            # Result evidence exercises count, sort, scores, and checksum of all qualifying users.
            suffix = f"""
                SELECT count(*) AS participants, sum(score) AS full_score,
                    sum(rank_position) AS sum_ranks, bool_and(valid) AS valid,
                    count(*) FILTER (WHERE global_id<={eligible}) AS eligible_count,
                    sum(score) FILTER (WHERE global_id<={eligible}) AS eligible_score,
                    sum(rank_position) FILTER (WHERE global_id<={eligible}) AS eligible_ranks,
                    sum(hashtextextended(global_id::text||':'||score::text||':'||rank_position::text,0)::numeric)
                        FILTER (WHERE global_id<={eligible}) AS eligible_digest
                FROM ranked CROSS JOIN guard
            """
            results = {}
            elapsed = {name:[] for name in queries}
            plans = {name:[] for name in queries}
            # Warmup and actual result; alternate order for the two measured plans.
            for name, prefix in queries.items():
                start = perf_counter()
                row = (await db_session.execute(text(prefix+suffix))).mappings().one()
                elapsed[name].append(round((perf_counter()-start)*1000,3))
                results[name] = dict(row)
                assert results[name]["valid"] is True
            for name in ("filter","narrow"):
                assert results[name]["participants"] == eligible
                for key in ("eligible_count","eligible_score","eligible_ranks","eligible_digest"):
                    assert results[name][key] == results["baseline"][key], (size,percentage,name,key)
            assert results["baseline"]["participants"] == size
            for order in (("baseline","filter","narrow"),("narrow","filter","baseline")):
                for name in order:
                    stmt = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "+queries[name]+suffix
                    plan = (await db_session.execute(text(stmt))).scalar_one()
                    if isinstance(plan,str):
                        plan=json.loads(plan)
                    report = plan[0]
                    root = report["Plan"]
                    nodes = []
                    def walk(node):
                        if node.get("CTE Name") in ("owner_scope","projection_durations") or node.get("Relation Name") in ("users","panels") or node.get("Node Type")=="WindowAgg":
                            nodes.append({key:node.get(key) for key in ("Node Type","Relation Name","CTE Name","Index Name","Actual Rows","Actual Loops")})
                        for sub in node.get("Plans",[]):
                            walk(sub)
                    walk(root)
                    plans[name].append({"execution_ms":report["Execution Time"],"planning_ms":report["Planning Time"],
                       **{key:root.get(key,0) for key in ("Shared Hit Blocks","Shared Read Blocks","Local Hit Blocks","Local Read Blocks","Temp Read Blocks","Temp Written Blocks")},
                       "nodes":nodes})
            summary={"size":size,"activ_pct":percentage,"eligible":eligible,"panels":panels,"avg_meta_bytes":avg_meta,
                     "results":results,"initial_wall_ms":elapsed,"plans":plans,
                     "median_ms":{name:median(p["execution_ms"] for p in ps) for name,ps in plans.items()}}
            rows_out.append(summary)
            emit("EFHC_RATING_BENCH_RESULT", summary)
    emit("EFHC_RATING_BENCH_DONE", {"cases":len(rows_out),
         "million":[{"activ_pct":r["activ_pct"],"median_ms":r["median_ms"]} for r in rows_out if r["size"]==1_000_000]})
    assert len(rows_out)==18
    await db_session.rollback()
