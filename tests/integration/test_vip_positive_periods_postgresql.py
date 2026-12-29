"""Scheduler/registry/SQL projection integration in isolated PostgreSQL."""
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.crud import vip_registry_crud as registry
from app.crud.temporal_energy_projection import (
    project_owner_generation, project_temporal_panel, settle_temporal_owner_nocommit,
    project_panel_page, write_projected_daily_ranks,
)
from app.domain.temporal_energy import Interval, WalletPeriod, project_panel_delta
from app.services import vip_positive_periods_service as svc
from app.core.system_locks import get_rate_base_d8, get_rate_vip_d8

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_scheduler_periods_and_exact_cumulative_energy(
    db_clean, integration_session_factory, monkeypatch,
):
    t = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=20)
    owner, market, item = ("0:" + c * 64 for c in ("a", "b", "1"))
    window = Interval(t, t + timedelta(seconds=10))
    monkeypatch.setattr(svc, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TONCENTER_API_KEY="",
    ))

    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.vip_wallet_binding_history "
            "(global_id,wallet_address,eligible_from) VALUES (:gid,:wallet,:start)"
        ), {"gid": gid, "wallet": owner, "start": t + timedelta(seconds=1)})
        await registry.stage_evidence(db, [{
            "nft_address": item, "nft_index": 0, "wallet_address": owner,
            "reported_real_owner": owner, "on_sale": False, "source": "snapshot",
            "tx_lt": 10, "tx_hash": None, "old_wallet_address": None,
            "effective_at": None, "observed_at": t, "superseded_at": window.end,
        },{
            "nft_address": item, "nft_index": 0, "wallet_address": market,
            "reported_real_owner": owner, "on_sale": True, "source": "snapshot",
            "tx_lt": 20, "tx_hash": None, "old_wallet_address": None,
            "effective_at": None, "observed_at": window.end, "superseded_at": None,
        },{
            "nft_address": item, "nft_index": 0, "wallet_address": market,
            "reported_real_owner": None, "on_sale": None, "source": "transfer",
            "tx_lt": 20, "tx_hash": "c"*64, "old_wallet_address": owner,
            "effective_at": t+timedelta(seconds=4), "observed_at": window.end,
            "superseded_at": None,
        }])
        for key, value in (
            (svc.BOOTSTRAP_KEY, {"kind": "prospective_binding_history", "completed_at": t.isoformat()}),
            (svc.OBSERVATION_KEY, {"kind": "observation_only", "observed_through": int(window.end.timestamp()), "event_feed_checked": True}),
        ):
            await db.execute(text(
                "INSERT INTO efhc_core.app_settings (key,value) VALUES (:key,:value) "
                "ON CONFLICT (key) DO UPDATE SET value=excluded.value"
            ), {"key": key, "value": json.dumps(value)})
        await db.execute(text("DELETE FROM efhc_core.app_settings WHERE key=:key"),
                         {"key": svc.POSITIVE_PROGRESS_KEY})
        await db.commit()

        result = await svc.qualify_positive_periods(db)
        assert result["status"] == "positive_periods_persisted"
        assert result["periods_changed"] == 1
        assert not result["complete_collection_coverage"]
        await db.commit()

        periods = (await db.execute(text(
            "SELECT vip_from,vip_until,prefix_us FROM efhc_core.vip_periods "
            "WHERE global_id=:gid ORDER BY vip_from"
        ), {"gid": gid})).all()
        assert [tuple(row) for row in periods] == [
            (t + timedelta(seconds=1), t + timedelta(seconds=4), 0),
        ]
        baseline = Decimal("2.00000000")
        as_of = t + timedelta(seconds=10, microseconds=123456)
        result = await project_temporal_panel(
            db, global_id=gid, baseline_at=t, baseline_kwh=baseline,
            expires_at=t + timedelta(seconds=11), as_of=as_of,
        )
        expected = project_panel_delta(
            start=t, expires_at=t + timedelta(seconds=11), as_of=as_of,
            proven_vip=[Interval(t + timedelta(seconds=1), t + timedelta(seconds=4))],
            base_rate=Decimal(get_rate_base_d8()), vip_rate=Decimal(get_rate_vip_d8()),
        )
        assert result.generated_kwh == baseline + expected.kwh
        assert result.remainder == expected.remainder
        assert result.vip_microseconds == 3_000_000
        assert not (await db.execute(text(
            "SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one()
        await db.rollback()


async def test_owner_generation_batch_uses_same_projection_without_writes(
    db_clean, integration_session_factory,
):
    t = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    as_of = t + timedelta(seconds=10, microseconds=123456)
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (total_generated_kwh,exchanged_kwh_total) "
            "VALUES (2,1) RETURNING global_id"
        ))).scalar_one()
        other = (await db.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.vip_periods "
            "(global_id,vip_from,vip_until,prefix_us) VALUES (:gid,:a,:b,0)"
        ), {"gid": gid, "a": t + timedelta(seconds=1),
            "b": t + timedelta(seconds=4)})
        for public_id, baseline, expiry in (
            ("PNL-98991001", Decimal("2"), t + timedelta(seconds=11)),
            ("PNL-98991002", Decimal("0"), t + timedelta(seconds=5)),
        ):
            await db.execute(text(
                "INSERT INTO efhc_core.panels "
                "(global_id,public_id,is_active,activated_at,expires_at,last_generated_at,generated_kwh) "
                "VALUES (:gid,:pid,true,:t,:expiry,:t,:baseline)"
            ), {"gid": gid, "pid": public_id, "t": t,
                "expiry": expiry, "baseline": baseline})
        await db.execute(text(
            "INSERT INTO efhc_core.panels "
            "(global_id,public_id,is_active,is_archived,activated_at,expires_at) "
            "VALUES (:gid,'PNL-98991003',false,false,:t,:expiry)"
        ), {"gid": gid, "t": t, "expiry": t + timedelta(days=180)})
        before = (await db.execute(text(
            "SELECT total_generated_kwh,exchanged_kwh_total FROM efhc_core.users "
            "WHERE global_id=:gid"
        ), {"gid": gid})).one()
        one = await project_temporal_panel(
            db, global_id=gid, baseline_at=t, baseline_kwh=Decimal("2"),
            expires_at=t+timedelta(seconds=11), as_of=as_of,
        )
        two = await project_temporal_panel(
            db, global_id=gid, baseline_at=t, baseline_kwh=Decimal("0"),
            expires_at=t+timedelta(seconds=5), as_of=as_of,
        )
        batch = await project_owner_generation(db, global_ids=[gid, other], as_of=as_of)
        assert batch[gid].total_generated_kwh == one.generated_kwh + two.generated_kwh
        assert batch[gid].available_kwh == batch[gid].total_generated_kwh - Decimal("1")
        assert batch[other].total_generated_kwh == 0
        after = (await db.execute(text(
            "SELECT total_generated_kwh,exchanged_kwh_total FROM efhc_core.users "
            "WHERE global_id=:gid"
        ), {"gid": gid})).one()
        assert before == after
        await db.execute(text(
            "UPDATE efhc_core.panels SET last_generated_at=NULL "
            "WHERE public_id='PNL-98991002'"
        ))
        with pytest.raises(ValueError, match="unqualified generation baseline"):
            await project_owner_generation(db, global_ids=[gid], as_of=as_of)
        await db.rollback()


async def test_temporal_financial_settlement_keeps_anchor_and_late_vip(
    db_clean, integration_session_factory,
):
    t = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=10)
    first = t + timedelta(seconds=2, microseconds=123)
    end = t + timedelta(seconds=4, microseconds=456)
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (meta) "
            "VALUES (jsonb_build_object('temporal_energy_enabled', true)) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.panels "
            "(global_id,public_id,activated_at,expires_at,last_generated_at) "
            "VALUES (:gid,'PNL-98991004',:t,:end,:t)"
        ), {"gid": gid, "t": t, "end": end})
        await db.execute(text(
            "SELECT global_id FROM efhc_core.users WHERE global_id=:gid FOR UPDATE"
        ), {"gid": gid})
        delta, initial = await settle_temporal_owner_nocommit(db, global_id=gid, as_of=first)
        assert delta == initial
        await db.execute(text(
            "INSERT INTO efhc_core.vip_periods "
            "(global_id,vip_from,vip_until,prefix_us) VALUES (:gid,:t,:first,0)"
        ), {"gid": gid, "t": t, "first": first})
        expected = await project_temporal_panel(
            db, global_id=gid, baseline_at=t, baseline_kwh=Decimal("0"),
            expires_at=end, as_of=end,
        )
        projected = await project_owner_generation(db, global_ids=[gid], as_of=end)
        pid = (await db.execute(text("SELECT id FROM efhc_core.panels WHERE global_id=:gid"), {"gid":gid})).scalar_one()
        page = await project_panel_page(db, global_id=gid, panel_ids=[pid], as_of=end)
        assert page[pid] == projected[gid].total_generated_kwh
        from app.crud import ranks_crud
        from app.services.ranks_service import _current_rank_rows
        # The release schema has no independent copy of generation.
        assert (await db.execute(text(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema='efhc_core' AND table_name='users' "
            "AND column_name='rank_score_kwh'"
        ))).scalar_one() == 0
        await write_projected_daily_ranks(db, as_of=end)
        stored = (await db.execute(text("SELECT rank_position FROM efhc_core.users WHERE global_id=:gid"), {"gid":gid})).one()
        assert stored[0] is not None
        row = (await ranks_crud.read_current_owner(db,gid)).one()
        ranks = await _current_rank_rows(db,[row],as_of=end)
        assert Decimal(ranks[0].total_kwh) == projected[gid].total_generated_kwh
        assert ranks[0].rank == stored[0]
        delta, total = await settle_temporal_owner_nocommit(db, global_id=gid, as_of=end)
        assert total == projected[gid].total_generated_kwh == expected.generated_kwh
        assert initial + delta == total
        await db.execute(text(
            "UPDATE efhc_core.panels SET is_active=false,is_archived=true,archived_at=:end "
            "WHERE global_id=:gid"
        ), {"gid": gid, "end": end})
        delta, repeated = await settle_temporal_owner_nocommit(
            db, global_id=gid, as_of=end+timedelta(seconds=10),
        )
        assert delta == 0 and repeated == total
        saved = (await db.execute(text(
            "SELECT generated_kwh,last_generated_at,meta->'temporal_energy_anchor'->>'at' "
            "FROM efhc_core.panels WHERE global_id=:gid"
        ), {"gid": gid})).one()
        assert saved[0] == total and saved[1] == end
        assert datetime.fromisoformat(saved[2]) == t
        await db.rollback()


async def test_current_registry_status_is_independent_of_confirmed_financial_history(
    db_clean, integration_session_factory,
):
    t = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    window = Interval(t,t+timedelta(seconds=10))
    wallet = "0:"+"c"*64
    item = "0:"+"2"*64
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.wallet_bindings "
            "(global_id,wallet_address,is_active,proof_verified) VALUES (:gid,:wallet,true,true)"
        ), {"gid":gid,"wallet":wallet})
        await db.execute(text(
            "INSERT INTO efhc_core.vip_wallet_binding_history "
            "(global_id,wallet_address,eligible_from) VALUES (:gid,:wallet,:t)"
        ), {"gid":gid,"wallet":wallet,"t":t})
        await registry.stage_evidence(db,[{
            "nft_address":item,"nft_index":1,"wallet_address":wallet,
            "reported_real_owner":wallet,"on_sale":False,"source":"snapshot",
            "tx_lt":11,"tx_hash":None,"old_wallet_address":None,
            "effective_at":None,"observed_at":t,"superseded_at":None,
        }])
        proof = (WalletPeriod(wallet,window),)
        await registry.persist_verified_vip_window(db,window=window,ownership=proof)
        assert await registry.enroll_qualified_temporal_owners(db,allowed_ids=set(),window=window,ownership=proof)==0
        assert await registry.enroll_qualified_temporal_owners(db,allowed_ids={gid},window=window,ownership=())==0
        assert await registry.enroll_qualified_temporal_owners(db,allowed_ids={gid},window=window,ownership=proof)==1
        assert await registry.enroll_qualified_temporal_owners(db,allowed_ids={gid},window=window,ownership=proof)==0
        assert await registry.reconcile_registry_vip_status(db,global_id=gid)==1
        async def flag():
            return (await db.execute(text("SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"),{"gid":gid})).scalar_one()
        assert await flag()
        assert await registry.reconcile_registry_vip_status(db,global_id=gid)==0
        assert await flag()
        await db.execute(text("UPDATE efhc_core.wallet_bindings SET is_active=false WHERE global_id=:gid"),{"gid":gid})
        await registry.close_ineligible_bindings(db,global_id=gid)
        assert await registry.reconcile_registry_vip_status(db,global_id=gid)==1
        assert not await flag()
        await db.rollback()


async def test_optimized_mass_rank_matches_individual_exact_projection(
    db_clean, integration_session_factory,
):
    from app.crud.temporal_energy_projection import (
        _RANK_SCORE_CTES, _OWNER_READ_PROJECTION_CTES, _PROJECTION_CTES, _rate_params,
    )

    t = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=30)
    end = t + timedelta(seconds=25, microseconds=987654)
    async with integration_session_factory() as db:
        gids = []
        for i in range(4):
            gid = (await db.execute(text(
                "INSERT INTO efhc_core.users (meta) VALUES "
                "(jsonb_build_object('temporal_energy_enabled',CAST(:enabled AS boolean))) RETURNING global_id"
            ), {"enabled":i%2==0})).scalar_one()
            gids.append(gid)
            await db.execute(text(
                "INSERT INTO efhc_core.panels "
                "(global_id,public_id,is_active,activated_at,expires_at,last_generated_at) "
                "VALUES (:gid,:pid,true,:t,:expires,:t)"
            ), {"gid":gid,"pid":f"PNL-9899200{i}","t":t,
                "expires":t+timedelta(seconds=20+i*3)})
            for start, stop, prefix in (
                [] if i==0 else
                [(t-timedelta(seconds=10),t-timedelta(seconds=5),0)] if i==1 else
                [(t+timedelta(seconds=1),t+timedelta(seconds=3),0),
                 (t+timedelta(seconds=6),t+timedelta(seconds=8),2000000),
                 (t+timedelta(seconds=18),t+timedelta(seconds=30),4000000)]
            ):
                await db.execute(text(
                    "INSERT INTO efhc_core.vip_periods(global_id,vip_from,vip_until,prefix_us) "
                    "VALUES (:gid,:start,:stop,:prefix)"
                ), {"gid":gid,"start":start,"stop":stop,"prefix":prefix})
        params = {"as_of":end,**_rate_params()}
        original = _RANK_SCORE_CTES.replace(_OWNER_READ_PROJECTION_CTES,_PROJECTION_CTES)
        select = " SELECT global_id,score,rank_position FROM ranked,guard WHERE guard.valid ORDER BY global_id"
        expected = (await db.execute(text("WITH "+original+select),params)).all()
        actual = (await db.execute(text("WITH "+_RANK_SCORE_CTES+select),params)).all()
        assert actual == expected
        individually = await project_owner_generation(db,global_ids=gids,as_of=end)
        assert {int(g):score for g,score,_ in actual if int(g) in gids} == {
            g: individually[g].total_generated_kwh for g in gids
        }
        await db.rollback()


async def test_base_cohort_enrollment_preserves_balances_and_excludes_legacy_vip(
    db_clean, integration_session_factory,
):
    t = datetime.now(UTC) - timedelta(minutes=5)
    async with integration_session_factory() as db:
        ids = []
        for vip in (False, True, False):
            gid = (await db.execute(text(
                "INSERT INTO efhc_core.users(is_vip,total_generated_kwh,exchanged_kwh_total) "
                "VALUES (:vip,1,0.25) RETURNING global_id"
            ), {"vip":vip})).scalar_one()
            ids.append(gid)
            await db.execute(text(
                "INSERT INTO efhc_core.panels(global_id,public_id,is_active,activated_at,"
                "expires_at,last_generated_at,generated_kwh) "
                "VALUES (:gid,:pid,true,:t,:end,:t,1)"
            ), {"gid":gid,"pid":f"PNL-9899300{len(ids)}","t":t,"end":t+timedelta(days=180)})
        await db.execute(text(
            "INSERT INTO efhc_core.vip_periods(global_id,vip_from,vip_until,prefix_us) "
            "VALUES (:gid,:t,:end,0)"
        ), {"gid":ids[2],"t":t,"end":t+timedelta(seconds=10)})
        await db.execute(text(
            "INSERT INTO efhc_core.wallet_bindings(global_id,wallet_address,is_active,proof_verified) "
            "VALUES (:gid,:wallet,true,true)"
        ), {"gid":ids[1],"wallet":"0:"+"d"*64})
        async def snapshot():
            return (await db.execute(text(
                "SELECT global_id,is_vip,total_generated_kwh,exchanged_kwh_total,"
                "main_balance,bonus_balance FROM efhc_core.users ORDER BY global_id"
            ))).all()
        before = await snapshot()
        panel_before = (await db.execute(text(
            "SELECT id,generated_kwh,last_generated_at,meta FROM efhc_core.panels ORDER BY id"
        ))).all()
        assert await registry.try_collection_lock(db)
        assert await registry.enroll_base_temporal_batch(db,batch_size=0)==0
        assert await registry.enroll_base_temporal_batch(db,batch_size=1000)==1
        assert await registry.enroll_base_temporal_batch(db,batch_size=1000)==0
        assert before == await snapshot()
        assert panel_before == (await db.execute(text(
            "SELECT id,generated_kwh,last_generated_at,meta FROM efhc_core.panels ORDER BY id"
        ))).all()
        enrolled = (await db.execute(text(
            "SELECT global_id FROM efhc_core.users WHERE meta->>'temporal_energy_enabled'='true'"
        ))).scalars().all()
        assert enrolled == [ids[0]]
        await db.rollback()


async def test_base_cutover_automatically_revokes_unbound_legacy_vip_only(
    db_clean, integration_session_factory,
):
    t = datetime.now(UTC) - timedelta(minutes=5)
    async with integration_session_factory() as db:
        gids = []
        for i in range(3):
            gid = (await db.execute(text(
                "INSERT INTO efhc_core.users(is_active,is_vip,vip_since,"
                "total_generated_kwh,exchanged_kwh_total,main_balance,bonus_balance) "
                "VALUES (true,true,:t,1,0.25,3,4) RETURNING global_id"
            ), {"t":t})).scalar_one()
            gids.append(gid)
            await db.execute(text(
                "INSERT INTO efhc_core.panels(global_id,public_id,is_active,activated_at,"
                "expires_at,last_generated_at,generated_kwh) "
                "VALUES (:gid,:pid,true,:t,:end,:t,1)"
            ), {"gid":gid,"pid":f"PNL-9899400{i}","t":t,"end":t+timedelta(days=180)})
        # A verified binding is protected on unknown NFT coverage.
        for gid, verified, wallet in (
            (gids[1], False, "0:"+"e"*64), (gids[2], True, "0:"+"f"*64),
        ):
            await db.execute(text(
                "INSERT INTO efhc_core.wallet_bindings(global_id,wallet_address,is_active,proof_verified) "
                "VALUES (:gid,:wallet,true,:verified)"
            ), {"gid":gid,"wallet":wallet,"verified":verified})
        async def financial():
            return (
                (await db.execute(text(
                    "SELECT global_id,total_generated_kwh,available_kwh,exchanged_kwh_total,"
                    "main_balance,bonus_balance FROM efhc_core.users ORDER BY global_id"
                ))).all(),
                (await db.execute(text(
                    "SELECT id,generated_kwh,last_generated_at,meta FROM efhc_core.panels ORDER BY id"
                ))).all(),
            )
        before = await financial()
        assert await registry.try_collection_lock(db)
        assert await registry.enroll_base_temporal_batch(db,batch_size=0)==0
        assert await registry.enroll_base_temporal_batch(db,batch_size=1)==1
        assert await registry.enroll_base_temporal_batch(db,batch_size=1)==1
        assert await registry.enroll_base_temporal_batch(db,batch_size=1000)==0
        rows = (await db.execute(text(
            "SELECT global_id,is_vip,vip_since,vip_checked_at,"
            "meta->>'temporal_energy_enabled',meta->>'temporal_pre_anchor_vip_pending' "
            "FROM efhc_core.users WHERE global_id=ANY(CAST(:ids AS bigint[])) ORDER BY global_id"
        ), {"ids":gids})).all()
        for row in rows[:2]:
            assert row[1] is False and row[2] is None and row[3] is not None
            assert row[4:] == ("true","true")
        assert rows[2][1] is True and rows[2][2] == t and rows[2][4] is None
        assert await financial() == before
        await db.rollback()


async def test_unbound_vip_default_independent_of_collection_and_enrollment_gate(
    db_clean, integration_session_factory,
):
    t = datetime.now(UTC) - timedelta(minutes=5)
    async with integration_session_factory() as db:
        gids = []
        for temporal in (False, True, True):
            gid = (await db.execute(text(
                "INSERT INTO efhc_core.users(is_active,is_vip,vip_since,main_balance,meta) "
                "VALUES (true,true,:t,3,jsonb_build_object("
                "'temporal_energy_enabled',CAST(:temporal AS boolean))) RETURNING global_id"
            ), {"t":t,"temporal":temporal})).scalar_one()
            gids.append(gid)
        await db.execute(text(
            "INSERT INTO efhc_core.wallet_bindings(global_id,wallet_address,is_active,proof_verified) "
            "VALUES (:gid,:wallet,true,true)"
        ), {"gid":gids[2],"wallet":"0:"+"a"*64})
        await db.execute(text(
            "INSERT INTO efhc_core.vip_periods(global_id,vip_from,vip_until,prefix_us) "
            "VALUES (:gid,:t,:end,0)"
        ), {"gid":gids[1],"t":t,"end":t+timedelta(seconds=10)})
        assert await registry.reconcile_unbound_vip_batch(db,batch_size=1)==1
        assert await registry.reconcile_unbound_vip_batch(db)==1
        assert await registry.reconcile_unbound_vip_batch(db)==0
        rows = (await db.execute(text(
            "SELECT global_id,is_vip,main_balance,meta->>'temporal_energy_enabled' "
            "FROM efhc_core.users WHERE global_id=ANY(CAST(:ids AS bigint[])) ORDER BY global_id"
        ), {"ids":gids})).all()
        assert [tuple(row) for row in rows] == [
            (gids[0],False,Decimal("3"),"true"),
            (gids[1],False,Decimal("3"),"true"),
            (gids[2],True,Decimal("3"),"true"),
        ]
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_periods WHERE global_id=:gid"
        ), {"gid":gids[1]})).scalar_one()==1
        await db.rollback()


async def test_account_vip_event_boundaries_union_detach_marketplace_and_replay(
    db_clean, integration_session_factory,
):
    """Exact synthetic events through the actual existing SQL materializer."""
    t = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=20)
    a, b, market = ("0:" + x * 64 for x in ("a", "b", "c"))
    at = lambda seconds: t + timedelta(seconds=seconds)

    def period(wallet, start, stop):
        return WalletPeriod(wallet, Interval(at(start), at(stop)))

    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users(is_active,is_vip,main_balance) "
            "VALUES (true,false,3) RETURNING global_id"
        ))).scalar_one()
        # A is bound at 2, B at 5. A detaches at 8, B stays bound.
        # B transfers its NFT to marketplace at 12, reacquires at 17,
        # then detaches as the final eligible wallet at 19.
        await db.execute(text(
            "INSERT INTO efhc_core.vip_wallet_binding_history "
            "(global_id,wallet_address,eligible_from,eligible_until) VALUES (:gid,:wallet,:start,:end)"
        ), [
            {"gid":gid,"wallet":a,"start":at(2),"end":at(8)},
            {"gid":gid,"wallet":b,"start":at(5),"end":at(19)},
        ])
        async def rows():
            return (await db.execute(text(
                "SELECT vip_from,vip_until,prefix_us FROM efhc_core.vip_periods "
                "WHERE global_id=:gid ORDER BY vip_from"
            ), {"gid":gid})).all()
        first = Interval(at(0),at(10))
        evidence1 = (period(a,0,10),period(b,0,10))
        assert await registry.persist_verified_vip_window(db,window=first,ownership=evidence1)==1
        assert [tuple(row) for row in await rows()] == [(at(2),at(10),0)]
        # Replay cannot create a second period or a second bonus.
        assert await registry.persist_verified_vip_window(db,window=first,ownership=evidence1)==0
        second = Interval(at(10),at(15))
        evidence2 = (period(a,10,15),period(b,10,12),period(market,12,15))
        assert await registry.persist_verified_vip_window(db,window=second,ownership=evidence2)==1
        assert [tuple(row) for row in await rows()] == [(at(2),at(12),0)]
        # A current flag is not the source of historical generation.
        await db.execute(text("UPDATE efhc_core.users SET is_vip=true WHERE global_id=:gid"), {"gid":gid})
        pending = await project_temporal_panel(
            db,global_id=gid,baseline_at=t,baseline_kwh=Decimal("0"),
            expires_at=at(25),as_of=at(20),
        )
        assert pending.vip_microseconds == 10_000_000
        third = Interval(at(15),at(20))
        evidence3 = (period(a,15,20),period(market,15,17),period(b,17,20))
        assert await registry.persist_verified_vip_window(db,window=third,ownership=evidence3)==1
        assert [tuple(row) for row in await rows()] == [
            (at(2),at(12),0),(at(17),at(19),10_000_000),
        ]
        await db.execute(text("UPDATE efhc_core.users SET is_vip=false WHERE global_id=:gid"), {"gid":gid})
        result = await project_temporal_panel(
            db,global_id=gid,baseline_at=t,baseline_kwh=Decimal("0"),
            expires_at=at(25),as_of=at(20),
        )
        base_rate, vip_rate = Decimal(get_rate_base_d8()), Decimal(get_rate_vip_d8())
        assert result.vip_microseconds == 12_000_000
        assert result.generated_kwh == base_rate*20+(vip_rate-base_rate)*12
        clipped = await project_temporal_panel(
            db,global_id=gid,baseline_at=at(6),baseline_kwh=Decimal("0"),
            expires_at=at(18),as_of=at(25),
        )
        assert clipped.vip_microseconds == 7_000_000
        assert clipped.generated_kwh == base_rate*12+(vip_rate-base_rate)*7
        assert (await db.execute(text(
            "SELECT main_balance FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid":gid})).scalar_one()==3
        await db.rollback()


async def test_unconfirmed_event_cannot_extend_financial_interval_or_advance_cursor(
    db_clean, integration_session_factory, monkeypatch,
):
    t = datetime.now(UTC).replace(microsecond=0)-timedelta(minutes=20)
    wallet, item = "0:"+"d"*64, "0:"+"4"*64
    monkeypatch.setattr(svc,"get_settings",lambda: SimpleNamespace(
        TON_NETWORK="mainnet",TONCENTER_API_KEY="",
    ))
    async with integration_session_factory() as db:
        gid=(await db.execute(text(
            "INSERT INTO efhc_core.users(is_active,is_vip) VALUES (true,true) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.vip_wallet_binding_history(global_id,wallet_address,eligible_from) "
            "VALUES (:gid,:wallet,:t)"
        ), {"gid":gid,"wallet":wallet,"t":t})
        await registry.stage_evidence(db,[{
            "nft_address":item,"nft_index":0,"wallet_address":wallet,
            "reported_real_owner":wallet,"on_sale":False,"source":"snapshot",
            "tx_lt":10,"tx_hash":None,"old_wallet_address":None,
            "effective_at":None,"observed_at":t,"superseded_at":None,
        }])
        await db.execute(text(
            "INSERT INTO efhc_core.vip_periods(global_id,vip_from,vip_until,prefix_us) "
            "VALUES (:gid,:start,:end,0)"
        ), {"gid":gid,"start":t,"end":t+timedelta(seconds=3)})
        progress=json.dumps({"kind":"positive_periods_only",
                             "processed_until":(t+timedelta(seconds=3)).isoformat()})
        for key,value in (
            (svc.BOOTSTRAP_KEY,json.dumps({"kind":"prospective_binding_history","completed_at":t.isoformat()})),
            (svc.OBSERVATION_KEY,json.dumps({"kind":"observation_only","observed_through":int((t+timedelta(seconds=10)).timestamp())})),
            (svc.POSITIVE_PROGRESS_KEY,progress),
        ):
            await db.execute(text(
                "INSERT INTO efhc_core.app_settings(key,value) VALUES (:key,:value) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            ), {"key":key,"value":value})
        await db.commit()
        result = await svc.qualify_positive_periods(db)
        assert result["status"] == "awaiting_checked_collection_feed"
        await db.rollback()
        assert (await db.execute(text(
            "SELECT vip_until FROM efhc_core.vip_periods WHERE global_id=:gid"
        ), {"gid":gid})).scalar_one()==t+timedelta(seconds=3)
        assert (await db.execute(text(
            "SELECT value FROM efhc_core.app_settings WHERE key=:key"
        ), {"key":svc.POSITIVE_PROGRESS_KEY})).scalar_one()==progress
        assert (await db.execute(text(
            "SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid":gid})).scalar_one()
        await db.rollback()


async def test_counted_capacity_exact_cutover_expiry_deactivation_page_and_rank(
    db_clean, integration_session_factory,
):
    """One bounded 1000-panel owner; exact D8 reference for every panel."""
    t = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    at = lambda sec: t + timedelta(seconds=sec)
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active,meta) "
            "VALUES (true,jsonb_build_object('temporal_energy_enabled',true)) "
            "RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.app_settings (key,value) "
            "VALUES ('energy.vip_capacity_cutover_at',:at) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value"
        ), {"at": at(1).isoformat()})
        wallet = "0:" + "a"*64
        await db.execute(text(
            "INSERT INTO efhc_core.vip_wallet_binding_history "
            "(global_id,wallet_address,eligible_from) VALUES (:gid,:wallet,:t)"
        ), {"gid":gid, "wallet":wallet, "t":t})
        evidence = (
            WalletPeriod(wallet, Interval(t,at(8)), "nft-1"),
            WalletPeriod(wallet, Interval(at(4),at(8)), "nft-2"),
            *(WalletPeriod(wallet, Interval(at(6),at(8)), f"nft-{n}") for n in range(3,11)),
        )
        window = Interval(t,at(8))
        assert await registry.persist_verified_vip_window(
            db, window=window, ownership=evidence,
        ) == 4
        assert await registry.persist_verified_vip_window(
            db, window=window, ownership=evidence,
        ) == 0
        rows = (await db.execute(text(
            "SELECT vip_from,vip_until,prefix_us,nft_count FROM efhc_core.vip_periods "
            "WHERE global_id=:gid ORDER BY vip_from"
        ), {"gid":gid})).all()
        assert [tuple(row) for row in rows] == [
            (t,at(1),0,None), (at(1),at(4),1_000_000,1),
            (at(4),at(6),4_000_000,2), (at(6),at(8),6_000_000,10),
        ]
        ids = (await db.execute(text("""
            INSERT INTO efhc_core.panels
                (global_id,public_id,is_active,is_archived,activated_at,expires_at,
                 last_generated_at,generated_kwh)
            SELECT :gid,'PNL-'||lpad((98000000+i)::text,8,'0'),true,false,
                :t,CASE WHEN i=1 THEN CAST(:first_exit AS timestamptz) ELSE CAST(:expiry AS timestamptz) END,:t,0
            FROM generate_series(1,1000) i ORDER BY i RETURNING id,public_id
        """), {"gid":gid,"t":t,"first_exit":at(3),"expiry":at(20)})).all()
        by_number = {int(public_id[-4:]): pid for pid,public_id in ids}
        # A protective deactivation consumes one slot until the actual event,
        # even though the cancelled panel's own generation is now zero.
        await db.execute(text("""
            UPDATE efhc_core.panels SET is_active=false,is_archived=false,
                meta=jsonb_build_object('protectively_voided',true,
                    'protective_events',jsonb_build_array(jsonb_build_object(
                        'op','protective_deactivate','at',CAST(:exit AS timestamptz),
                        'previous_lifecycle',jsonb_build_object(
                            'is_active',true,'is_archived',false,
                            'activated_at',activated_at,'expires_at',expires_at))))
            WHERE id=:pid
        """), {"pid":by_number[2],"exit":at(2)})
        def expected(number):
            if number==2:
                return Decimal("0")
            expiry = at(3) if number==1 else at(20)
            bonus = [Interval(t,at(1))]
            first = (1 if number<=100 else 2 if number==101 else
                     3 if number==102 else 4 if number<=202 else 6)
            bonus.append(Interval(at(first),at(8)))
            return project_panel_delta(start=t,expires_at=expiry,as_of=at(8),
                proven_vip=bonus,base_rate=get_rate_base_d8(),
                vip_rate=get_rate_vip_d8()).kwh
        total = sum((expected(number) for number in range(1,1001)),Decimal("0"))
        whole = (await project_owner_generation(db,global_ids=[gid],as_of=at(8),
                                                include_active_panels=True))[gid]
        assert whole.total_generated_kwh==total
        assert len(whole.active_panel_projection)==998
        selected = [1,2,99,100,101,102,103,199,200,201,202,203,1000]
        page = await project_panel_page(db,global_id=gid,
            panel_ids=[by_number[number] for number in selected],as_of=at(8))
        assert page=={by_number[number]:expected(number) for number in selected}
        individual = await project_temporal_panel(db,global_id=gid,
            panel_id=by_number[101],baseline_at=t,baseline_kwh=Decimal("0"),
            expires_at=at(20),as_of=at(8))
        assert individual.generated_kwh==expected(101)
        await write_projected_daily_ranks(db,as_of=at(8))
        from app.crud.temporal_energy_projection import read_projected_live_rank
        ranked = await read_projected_live_rank(db,as_of=at(8),global_id=gid)
        assert ranked.one()[3]==total
        await db.execute(text(
            "SELECT global_id FROM efhc_core.users WHERE global_id=:gid FOR UPDATE"
        ), {"gid":gid})
        delta, settled = await settle_temporal_owner_nocommit(db,global_id=gid,as_of=at(8))
        assert delta==settled==total
        delta2, settled2 = await settle_temporal_owner_nocommit(db,global_id=gid,as_of=at(8))
        assert delta2==0 and settled2==total
        await db.rollback()
