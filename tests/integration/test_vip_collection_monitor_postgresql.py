"""Isolated PostgreSQL evidence/cursor atomicity and restart replay."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.integrations.vip_collection_api import SnapshotItem, Transfer
from app.crud.vip_registry_crud import (
    bootstrap_verified_bindings, current_direct_vip_global_ids,
    persist_verified_vip_window, stage_evidence, supersede,
)
from app.domain.temporal_energy import Interval, WalletPeriod
from app.services import vip_collection_monitor as monitor

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_collection_observation_is_idempotent_and_not_financial(
    db_clean, integration_session_factory, monkeypatch,
):
    factory = integration_session_factory
    monkeypatch.setattr(monitor, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TONCENTER_API_KEY="",
    ))
    item = "0:" + "1" * 64
    old = "0:" + "a" * 64
    new = "0:" + "b" * 64
    t = datetime.now(UTC).replace(microsecond=0)
    snapshot = (SnapshotItem(item, 0, new, new, False, 100),)
    events = (Transfer(item, old, new, 100, "c" * 64, t),)

    async def source(**kwargs):
        return snapshot, events

    monkeypatch.setattr(monitor, "read_collection", source)
    async with factory() as db:
        first = await monitor.observe_collection(db)
        await db.commit()
    assert first["new_transfers"] == 1
    assert not first["financial_coverage"]
    async with factory() as db:
        second = await monitor.observe_collection(db)
        await db.commit()
    assert second["new_transfers"] == 0
    async with factory() as db:
        counts = (await db.execute(text(
            "SELECT count(*) FILTER (WHERE source='snapshot' AND superseded_at IS NULL), "
            "count(*) FILTER (WHERE source='transfer') FROM efhc_core.vip_nft_owners"
        ))).one()
        assert tuple(counts) == (1, 1)
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_periods"
        ))).scalar_one() == 0

    async def unavailable(**kwargs):
        raise ValueError("incomplete provider response")

    monkeypatch.setattr(monitor, "read_collection", unavailable)
    async with factory() as db:
        with pytest.raises(ValueError):
            await monitor.observe_collection(db)
        await db.rollback()
    async with factory() as db:
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_nft_owners"
        ))).scalar_one() == 2


async def test_marketplace_custody_does_not_grant_vip_and_return_restores_candidate(
    db_clean, integration_session_factory,
):
    """Direct owner only; multiple NFTs are OR, unverified bindings excluded."""
    owner = "0:" + "a" * 64
    market = "0:" + "b" * 64
    unverified = "0:" + "c" * 64
    first = "0:" + "1" * 64
    second = "0:" + "2" * 64
    now = datetime.now(UTC)

    def snapshot(item, index, wallet, lt, *, sale=False):
        return {
            "nft_address": item, "nft_index": index, "wallet_address": wallet,
            "reported_real_owner": owner, "on_sale": sale, "source": "snapshot",
            "tx_lt": lt, "tx_hash": None, "old_wallet_address": None,
            "effective_at": None, "observed_at": now, "superseded_at": None,
        }

    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        other = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.wallet_bindings "
            "(global_id,wallet_address,is_active,proof_verified) "
            "VALUES (:gid,:wallet,TRUE,:verified)"
        ), [{"gid": gid, "wallet": owner, "verified": True},
            {"gid": other, "wallet": unverified, "verified": False}])
        await stage_evidence(db, [
            snapshot(first, 0, owner, 1),
            snapshot(second, 1, owner, 1),
            snapshot("0:" + "3" * 64, 2, unverified, 1),
        ])
        assert await current_direct_vip_global_ids(db) == {gid}

        async def move(item, index, wallet, lt, *, sale=False):
            row_id = (await db.execute(text(
                "SELECT id FROM efhc_core.vip_nft_owners "
                "WHERE nft_address=:item AND source='snapshot' AND superseded_at IS NULL"
            ), {"item": item})).scalar_one()
            await supersede(db, [row_id], now)
            await stage_evidence(db, [snapshot(item, index, wallet, lt, sale=sale)])

        await move(first, 0, market, 2, sale=True)
        assert await current_direct_vip_global_ids(db) == {gid}
        await move(second, 1, market, 2, sale=True)
        assert await current_direct_vip_global_ids(db) == set()
        await move(first, 0, owner, 3)
        assert await current_direct_vip_global_ids(db) == {gid}
        await db.execute(text(
            "UPDATE efhc_core.wallet_bindings SET is_active=FALSE WHERE global_id=:gid"
        ), {"gid": gid})
        assert await current_direct_vip_global_ids(db) == set()
        assert not (await db.execute(text(
            "SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one()
        await db.rollback()


async def test_bootstrap_existing_verified_bindings_once(
    db_clean, integration_session_factory,
):
    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.wallet_bindings "
            "(global_id,wallet_address,is_active,proof_verified) "
            "VALUES (:gid,:addr,:active,:verified)"
        ), [
            {"gid": gid, "addr": "0:" + "a" * 64, "active": True, "verified": True},
            {"gid": gid, "addr": "0:" + "b" * 64, "active": False, "verified": True},
            {"gid": gid, "addr": "0:" + "c" * 64, "active": True, "verified": False},
        ])
        assert await bootstrap_verified_bindings(db) == 1
        assert await bootstrap_verified_bindings(db) == 0
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_wallet_binding_history "
            "WHERE global_id=:gid AND eligible_until IS NULL"
        ), {"gid": gid})).scalar_one() == 1
        await db.rollback()


async def test_materialize_verified_owner_union_prefix_and_replay(
    db_clean, integration_session_factory,
):
    t = datetime(2026, 1, 1, tzinfo=UTC)
    w1, w2 = "0:" + "a" * 64, "0:" + "b" * 64

    def at(seconds):
        return t + timedelta(seconds=seconds)

    def period(wallet, start, end):
        return WalletPeriod(wallet, Interval(at(start), at(end)))

    async with integration_session_factory() as db:
        gid = (await db.execute(text(
            "INSERT INTO efhc_core.users (is_active) VALUES (TRUE) RETURNING global_id"
        ))).scalar_one()
        await db.execute(text(
            "INSERT INTO efhc_core.vip_wallet_binding_history "
            "(global_id,wallet_address,eligible_from,eligible_until) "
            "VALUES (:gid,:wallet,:start,:end)"
        ), [
            {"gid": gid, "wallet": w1, "start": at(2), "end": at(8)},
            {"gid": gid, "wallet": w2, "start": at(5), "end": None},
        ])
        first = Interval(at(0), at(10))
        evidence = (period(w1, 0, 7), period(w2, 6, 10))
        assert await persist_verified_vip_window(db, window=first, ownership=evidence) == 1
        assert await persist_verified_vip_window(db, window=first, ownership=evidence) == 0
        second = Interval(at(10), at(20))
        assert await persist_verified_vip_window(
            db, window=second, ownership=(period(w2, 10, 12), period(w2, 15, 20)),
        ) == 2
        rows = (await db.execute(text(
            "SELECT vip_from,vip_until,prefix_us FROM efhc_core.vip_periods "
            "WHERE global_id=:gid ORDER BY vip_from"
        ), {"gid": gid})).all()
        assert [tuple(row) for row in rows] == [
            (at(2), at(12), 0), (at(15), at(20), 10_000_000),
        ]
        assert await persist_verified_vip_window(db, window=first, ownership=evidence) == 0
        with pytest.raises(ValueError, match="requires reconciliation"):
            await persist_verified_vip_window(
                db, window=Interval(at(12), at(15)), ownership=(period(w2, 12, 15),),
            )
        assert not (await db.execute(text(
            "SELECT is_vip FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one()
        await db.rollback()


async def test_snapshot_high_watermark_survives_unchanged_owner_and_rejects_stale_state(
    db_clean, integration_session_factory, monkeypatch,
):
    """A newer same-owner snapshot must still advance the item's LT."""
    monkeypatch.setattr(monitor,"get_settings",lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TONCENTER_API_KEY="",
    ))
    item, owner, other = ("0:" + x * 64 for x in ("1","a","b"))
    snapshots = (SnapshotItem(item,0,owner,owner,False,100),)
    async def source(**kwargs):
        return snapshots, ()
    monkeypatch.setattr(monitor,"read_collection",source)
    async with integration_session_factory() as db:
        await monitor.observe_collection(db)
        await db.commit()
        snapshots = (SnapshotItem(item,0,owner,owner,False,120),)
        same = await monitor.observe_collection(db)
        assert same["changed_wallets"] == 0
        await db.commit()
        async def current():
            return (await db.execute(text(
                "SELECT wallet_address,tx_lt FROM efhc_core.vip_nft_owners "
                "WHERE source='snapshot' AND superseded_at IS NULL"
            ))).one()
        assert tuple(await current()) == (owner,120)
        await db.rollback()
        snapshots = (SnapshotItem(item,0,other,other,False,110),)
        with pytest.raises(ValueError,match="stale or conflicting collection snapshot"):
            await monitor.observe_collection(db)
        await db.rollback()
        assert tuple(await current()) == (owner,120)
        await db.rollback()


async def test_collection_restart_replays_all_transfers_once_and_recovers_vip_history(
    db_clean, integration_session_factory, monkeypatch,
):
    import json
    from app.services import vip_positive_periods_service as finance
    from app.crud import vip_registry_crud as registry

    t = datetime.now(UTC).replace(microsecond=0)-timedelta(hours=1)
    at = lambda sec: t+timedelta(seconds=sec)
    item, a, b, market = ("0:"+x*64 for x in ("1","a","b","c"))
    settings = SimpleNamespace(TON_NETWORK="mainnet", TONCENTER_API_KEY="")
    monkeypatch.setattr(monitor,"get_settings",lambda:settings)
    monkeypatch.setattr(finance,"get_settings",lambda:settings)
    snapshots = (SnapshotItem(item,0,a,a,False,10),)
    events = ()
    failing = False
    requests = []
    async def source(**kwargs):
        requests.append(kwargs)
        if failing:
            raise ValueError("provider unavailable")
        return snapshots,events
    monkeypatch.setattr(monitor,"read_collection",source)
    factory = integration_session_factory
    # Seed a previously successful observation with a historic known anchor.
    async with factory() as db:
        ids = []
        for wallet in (a,b):
            gid = (await db.execute(text(
                "INSERT INTO efhc_core.users(is_active) VALUES(true) RETURNING global_id"
            ))).scalar_one()
            ids.append(gid)
            await db.execute(text(
                "INSERT INTO efhc_core.vip_wallet_binding_history(global_id,wallet_address,eligible_from) "
                "VALUES(:gid,:wallet,:t)"
            ),{"gid":gid,"wallet":wallet,"t":t})
        await registry.stage_evidence(db,[{
            "nft_address":item,"nft_index":0,"wallet_address":a,"reported_real_owner":a,
            "on_sale":False,"source":"snapshot","tx_lt":10,"tx_hash":None,
            "old_wallet_address":None,"effective_at":None,"observed_at":t,"superseded_at":None,
        }])
        initial = {
            finance.BOOTSTRAP_KEY:{"kind":"prospective_binding_history","completed_at":t.isoformat()},
            finance.OBSERVATION_KEY:{"kind":"observation_only","observed_through":int(at(10).timestamp()),"event_feed_checked":True},
            finance.POSITIVE_PROGRESS_KEY:{"kind":"positive_periods_only","processed_until":at(10).isoformat()},
        }
        for key,value in initial.items():
            await db.execute(text("INSERT INTO efhc_core.app_settings(key,value) VALUES(:key,:value) ON CONFLICT(key) DO UPDATE SET value=excluded.value"),{"key":key,"value":json.dumps(value)})
        await registry.persist_verified_vip_window(db,window=Interval(t,at(10)),ownership=(WalletPeriod(a,Interval(t,at(10))),))
        await db.commit()
    async def cursor(db,key):
        return (await db.execute(text("SELECT value FROM efhc_core.app_settings WHERE key=:key"),{"key":key})).scalar_one()
    failing = True
    async with factory() as db:
        with pytest.raises(ValueError,match="provider unavailable"):
            await monitor.observe_collection(db)
        await db.rollback()
        assert json.loads(await cursor(db,finance.OBSERVATION_KEY))==initial[finance.OBSERVATION_KEY]
        assert json.loads(await cursor(db,finance.POSITIVE_PROGRESS_KEY))==initial[finance.POSITIVE_PROGRESS_KEY]
    failing = False
    snapshots = (SnapshotItem(item,0,a,a,False,40),)
    events = (Transfer(item,a,b,20,"2"*64,at(20)),
              Transfer(item,b,market,30,"3"*64,at(30)),
              Transfer(item,market,a,40,"4"*64,at(40)))
    # A missing middle event must be rejected, even though ending owner matches.
    complete = events
    events = (complete[0],complete[2])
    async with factory() as db:
        with pytest.raises(ValueError,match="incomplete collection ownership"):
            await monitor.observe_collection(db)
        await db.rollback()
        assert json.loads(await cursor(db,finance.OBSERVATION_KEY))==initial[finance.OBSERVATION_KEY]
    events = complete
    async with factory() as db:
        result = await monitor.observe_collection(db)
        assert result["new_transfers"]==3
        assert requests[-1]["start_utime"] <= int(at(10).timestamp())
        await db.commit()
    async with factory() as db:
        result = await finance.qualify_positive_periods(db)
        assert result["status"]=="positive_periods_persisted"
        await db.commit()
        end = datetime.fromisoformat(result["processed_until"])
        rows = (await db.execute(text("SELECT global_id,vip_from,vip_until,prefix_us FROM efhc_core.vip_periods ORDER BY global_id,vip_from"))).all()
        assert [tuple(row) for row in rows]==[
            (ids[0],t,at(20),0),(ids[0],at(40),end,20_000_000),
            (ids[1],at(20),at(30),0),
        ]
    async with factory() as db:
        result = await monitor.observe_collection(db)
        assert result["new_transfers"]==0
        await db.commit()
        await finance.qualify_positive_periods(db)
        await db.commit()
        assert (await db.execute(text("SELECT count(*) FROM efhc_core.vip_nft_owners WHERE source='transfer'"))).scalar_one()==3
        assert (await db.execute(text("SELECT count(*) FROM efhc_core.vip_periods"))).scalar_one()==3
        assert (await db.execute(text("SELECT count(*) FROM efhc_core.vip_periods WHERE global_id=:gid AND vip_from=:t"),{"gid":ids[0],"t":at(40)})).scalar_one()==1


async def test_first_seen_item_recovers_recorded_acquisition_before_snapshot(
    db_clean, integration_session_factory,
):
    from app.crud import vip_registry_crud as registry

    t = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    def at(seconds):
        return t + timedelta(seconds=seconds)

    item, a, b, old = ("0:"+x*64 for x in ("1","a","b","c"))
    async with integration_session_factory() as db:
        await registry.stage_evidence(db, [
            {"nft_address":item,"nft_index":0,"wallet_address":b,
             "reported_real_owner":b,"on_sale":False,"source":"snapshot",
             "tx_lt":30,"tx_hash":None,"old_wallet_address":None,
             "effective_at":None,"observed_at":at(40),"superseded_at":None},
            {"nft_address":item,"nft_index":0,"wallet_address":a,
             "reported_real_owner":None,"on_sale":None,"source":"transfer",
             "tx_lt":10,"tx_hash":"a"*64,"old_wallet_address":old,
             "effective_at":at(10),"observed_at":at(40),"superseded_at":None},
            {"nft_address":item,"nft_index":0,"wallet_address":b,
             "reported_real_owner":None,"on_sale":None,"source":"transfer",
             "tx_lt":20,"tx_hash":"b"*64,"old_wallet_address":a,
             "effective_at":at(20),"observed_at":at(40),"superseded_at":None},
        ])
        count, periods = await registry.read_collection_event_window(
            db,start=t,end=at(35),observed_through=at(40),
        )
        assert count == 1
        assert periods == (WalletPeriod(a,Interval(at(10),at(20))),
                           WalletPeriod(b,Interval(at(20),at(35))))
        # No entitlement invented before the first recorded acquisition.
        assert all(period.wallet != old for period in periods)
        # Replaying the next financial window does not duplicate elapsed time.
        _, tail = await registry.read_collection_event_window(
            db,start=at(35),end=at(45),observed_through=at(45),
        )
        assert tail == (WalletPeriod(b,Interval(at(35),at(45))),)
        await db.execute(text(
            "DELETE FROM efhc_core.vip_nft_owners WHERE source='transfer' AND tx_lt=20"
        ))
        with pytest.raises(ValueError,match="does not reach snapshot anchor"):
            await registry.read_collection_event_window(
                db,start=t,end=at(35),observed_through=at(40),
            )
        await db.rollback()


@pytest.mark.parametrize("retains_vip", [True, False])
async def test_late_event_behind_financial_cursor_replays_only_monotonic_history(
    db_clean, integration_session_factory, monkeypatch, retains_vip,
):
    import json
    from app.services import vip_positive_periods_service as finance

    t = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)

    def at(sec):
        return t + timedelta(seconds=sec)

    item, other, a, b = ("0:" + x * 64 for x in ("1", "2", "a", "b"))
    monkeypatch.setattr(monitor, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TONCENTER_API_KEY="",
    ))
    monkeypatch.setattr(finance, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TONCENTER_API_KEY="",
    ))
    snapshots = [SnapshotItem(item, 0, a, a, False, 40)]
    if retains_vip:
        snapshots.append(SnapshotItem(other, 1, a, a, False, 10))
    events = (Transfer(item, a, b, 20, "2" * 64, at(20)),
              Transfer(item, b, a, 40, "4" * 64, at(40)))

    async def source(**kwargs):
        return tuple(snapshots), events

    monkeypatch.setattr(monitor, "read_collection", source)
    async with integration_session_factory() as db:
        gids = []
        for wallet in (a, b):
            gid = (await db.execute(text(
                "INSERT INTO efhc_core.users(is_active) VALUES(true) RETURNING global_id"
            ))).scalar_one()
            gids.append(gid)
            await db.execute(text(
                "INSERT INTO efhc_core.vip_wallet_binding_history"
                "(global_id,wallet_address,eligible_from) VALUES(:gid,:wallet,:t)"
            ), {"gid": gid, "wallet": wallet, "t": t})

        def snapshot(addr, idx, lt, observed, superseded=None):
            return {
                "nft_address": addr, "nft_index": idx, "wallet_address": a,
                "reported_real_owner": a, "on_sale": False, "source": "snapshot",
                "tx_lt": lt, "tx_hash": None, "old_wallet_address": None,
                "effective_at": None, "observed_at": observed,
                "superseded_at": superseded,
            }

        rows = [snapshot(item, 0, 10, at(-1), at(60)),
                snapshot(item, 0, 40, at(60))]
        if retains_vip:
            rows.append(snapshot(other, 1, 10, at(-1)))
        await stage_evidence(db, rows)
        markers = {
            finance.BOOTSTRAP_KEY: {"kind": "prospective_binding_history",
                                    "completed_at": t.isoformat()},
            finance.OBSERVATION_KEY: {"kind": "observation_only",
                                      "observed_through": int(at(60).timestamp()),
                                      "event_feed_checked": True},
            finance.POSITIVE_PROGRESS_KEY: {"kind": "positive_periods_only",
                                            "processed_until": at(60).isoformat()},
        }
        for key, value in markers.items():
            await db.execute(text(
                "INSERT INTO efhc_core.app_settings(key,value) VALUES(:key,:value) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            ), {"key": key, "value": json.dumps(value)})
        await persist_verified_vip_window(
            db, window=Interval(t, at(60)),
            ownership=(WalletPeriod(a, Interval(t, at(60))),),
        )
        before = (await db.execute(text(
            "SELECT global_id,total_generated_kwh,main_balance,bonus_balance "
            "FROM efhc_core.users WHERE global_id IN (:a,:b) ORDER BY global_id"
        ), {"a": gids[0], "b": gids[1]})).all()
        await db.commit()

    async with integration_session_factory() as db:
        if retains_vip:
            result = await monitor.observe_collection(db)
            assert result["new_transfers"] == result["late_transfers"] == 2
            assert result["late_owners_reconciled"] == 1
            await db.commit()
        else:
            result = await monitor.observe_collection(db)
            assert result["status"] == "late_financial_conflict"
            assert result["held_owners"] == 1
            assert result["new_conflict_events"] == 2
            await db.commit()

    async with integration_session_factory() as db:
        actual = (await db.execute(text(
            "SELECT global_id,vip_from,vip_until,prefix_us FROM efhc_core.vip_periods "
            "ORDER BY global_id,vip_from"
        ))).all()
        expected = [(gids[0], t, at(60), 0)]
        if retains_vip:
            expected.append((gids[1], at(20), at(40), 0))
        assert [tuple(row) for row in actual] == expected
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.vip_nft_owners WHERE source='transfer'"
        ))).scalar_one() == (2 if retains_vip else 0)
        assert (await db.execute(text(
            "SELECT count(*) FROM efhc_core.scheduler_task_log "
            "WHERE task_name='vip_late_evidence_reconcile'"
        ))).scalar_one() == int(retains_vip)
        for key in (finance.POSITIVE_PROGRESS_KEY, finance.OBSERVATION_KEY):
            value = (await db.execute(text(
                "SELECT value FROM efhc_core.app_settings WHERE key=:key"
            ), {"key": key})).scalar_one()
            if key == finance.POSITIVE_PROGRESS_KEY or not retains_vip:
                assert json.loads(value) == markers[key]
        after = (await db.execute(text(
            "SELECT global_id,total_generated_kwh,main_balance,bonus_balance "
            "FROM efhc_core.users WHERE global_id IN (:a,:b) ORDER BY global_id"
        ), {"a": gids[0], "b": gids[1]})).all()
        assert after == before
        if not retains_vip:
            from app.crud import vip_registry_crud as registry, transactions_crud
            from app.services import vip_positive_periods_service as finance
            pending = await registry.pending_late_conflicts(db)
            assert set(pending) == {"2" * 64, "4" * 64}
            hold = (await transactions_crud.lock_exchange_state(
                db, {"global_id": gids[0]},
            )).one()
            assert hold[5] is True
            other_state = (await transactions_crud.lock_exchange_state(
                db, {"global_id": gids[1]},
            )).one()
            assert other_state[5] is False
            await db.rollback()
            again = await monitor.observe_collection(db)
            assert again["status"] == "late_financial_conflict"
            assert again["new_conflict_events"] == 0
            await db.commit()
            assert len(await registry.pending_late_conflicts(db)) == 2
            assert (await finance.qualify_positive_periods(db))["status"] == "late_financial_conflict"
            assert (await db.execute(text(
                "SELECT count(*) FROM efhc_core.scheduler_task_log "
                "WHERE task_name='vip_late_financial_conflict'"
            ))).scalar_one() == 1
            # A later verified acquisition of a second NFT proves that A
            # retained VIP during the entire gap. No balance rewrite needed.
            await db.rollback()
            snapshots.append(SnapshotItem(other, 1, a, a, False, 10))
            # Supply an independently recovered pre-window snapshot anchor
            # in the isolated fixture. The normal provider does not invent it.
            await stage_evidence(db, [snapshot(other, 1, 10, at(-1))])
            await db.commit()
            restored = await monitor.observe_collection(db)
            assert restored["status"] == "observed"
            assert restored["new_transfers"] == 2
            await db.commit()
            assert not await registry.pending_late_conflicts(db)
            state = (await transactions_crud.lock_exchange_state(
                db, {"global_id": gids[0]},
            )).one()
            assert state[5] is False
            assert (await db.execute(text(
                "SELECT count(*) FROM efhc_core.app_settings "
                "WHERE CASE WHEN starts_with(key,:prefix) THEN CAST(value AS jsonb)->>'status'='resolved' ELSE false END"
            ), {"prefix": registry.LATE_CONFLICT_PREFIX})).scalar_one() == 2
            await db.rollback()
        if retains_vip:
            again = await monitor.observe_collection(db)
            assert again["new_transfers"] == again["late_transfers"] == 0
            await db.commit()
            assert (await db.execute(text(
                "SELECT count(*) FROM efhc_core.scheduler_task_log "
                "WHERE task_name='vip_late_evidence_reconcile'"
            ))).scalar_one() == 1


@pytest.mark.parametrize("exchanged,accepted", [
    ("0.00010000", True), ("0.00044000", False),
])
async def test_late_checkpoint_correction_preserves_exchange_and_anchor(
    db_clean, integration_session_factory, exchanged, accepted,
):
    from decimal import Decimal
    from app.crud.temporal_energy_projection import reconcile_temporal_checkpoint_nocommit

    t = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    checkpoint = t + timedelta(seconds=60)
    # Before: sixty VIP seconds, 0.00044460. After: forty VIP seconds
    # and twenty BASE seconds, 0.00043480. Exact reduction 0.00000980.
    async with integration_session_factory() as db:
        gid = (await db.execute(text("""
            INSERT INTO efhc_core.users(
                is_active,total_generated_kwh,exchanged_kwh_total,meta
            ) VALUES(true,0.00044460,:ex,jsonb_build_object('temporal_energy_enabled',true))
            RETURNING global_id
        """), {"ex": Decimal(exchanged)})).scalar_one()
        await db.execute(text("""
            INSERT INTO efhc_core.panels(
                global_id,is_active,is_archived,public_id,activated_at,
                expires_at,last_generated_at,generated_kwh,base_gen_per_sec,meta
            ) VALUES(:gid,true,false,'PNL-98991999',:t,:expires,:checkpoint,
                0.00044460,0.00000692,jsonb_build_object('temporal_energy_anchor',
                    jsonb_build_object('at',CAST(:t AS timestamptz),'kwh',0)))
        """), {"gid": gid, "t": t, "checkpoint": checkpoint,
               "expires": t + timedelta(days=180)})
        await db.execute(text("""
            INSERT INTO efhc_core.vip_periods(global_id,vip_from,vip_until,prefix_us)
            VALUES(:gid,:t,:a,0),(:gid,:b,:checkpoint,20000000)
        """), {"gid": gid, "t": t, "a": t + timedelta(seconds=20),
               "b": t + timedelta(seconds=40), "checkpoint": checkpoint})
        await db.execute(text(
            "SELECT global_id FROM efhc_core.users WHERE global_id=:gid FOR UPDATE"
        ), {"gid": gid})
        if accepted:
            result = await reconcile_temporal_checkpoint_nocommit(
                db, global_id=gid, as_of=checkpoint,
            )
            assert Decimal(result["delta_kwh"]) == Decimal("-0.00000980")
            assert Decimal(result["corrected_kwh"]) == Decimal("0.00043480")
            again = await reconcile_temporal_checkpoint_nocommit(
                db, global_id=gid, as_of=checkpoint,
            )
            assert Decimal(again["delta_kwh"]) == 0
        else:
            with pytest.raises(ValueError, match="non-monotonic financial reconciliation"):
                await reconcile_temporal_checkpoint_nocommit(
                    db, global_id=gid, as_of=checkpoint,
                )
        actual = (await db.execute(text("""
            SELECT u.total_generated_kwh,u.exchanged_kwh_total,p.generated_kwh,
                   p.last_generated_at,p.meta->'temporal_energy_anchor'->>'kwh'
            FROM efhc_core.users u JOIN efhc_core.panels p USING(global_id)
            WHERE u.global_id=:gid
        """), {"gid": gid})).one()
        expected = Decimal("0.00043480" if accepted else "0.00044460")
        assert tuple(actual) == (expected, Decimal(exchanged), expected, checkpoint, "0")
        await db.rollback()
