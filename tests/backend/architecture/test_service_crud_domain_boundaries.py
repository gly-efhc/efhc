from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.crud import bank_metrics_snapshot_crud, ranks_crud, skins_crud
from app.identity.nonfinancial_owner import NonFinancialReadOwner
from app.services import bank_metrics_snapshot_service, profile_history_service, ranks_service, skins_service


def _session(*results):
    db = MagicMock()
    db.execute = AsyncMock(side_effect=list(results))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


@pytest.mark.asyncio
async def test_bank_snapshot_query_order_and_no_commit():
    source = MagicMock()
    source.mappings.return_value.one.return_value = {"reserve_efhc_d8": 123}
    stored = MagicMock()
    stored.mappings.return_value.one.return_value = {"reserve_efhc_d8": 123}
    db = _session(None, source, stored)
    assert await bank_metrics_snapshot_service.refresh_bank_metrics_snapshot(db) == {"reserve_efhc_d8": 123}
    calls = db.execute.await_args_list
    assert str(calls[0].args[0]) == "SET LOCAL statement_timeout = '1500ms'"
    assert calls[1].args[0] is bank_metrics_snapshot_crud._SOURCE_SQL
    assert calls[2].args[0] is bank_metrics_snapshot_crud._UPSERT_SQL
    assert calls[2].args[1] == bank_metrics_snapshot_service.calculate_bank_metrics_snapshot({"reserve_efhc_d8": 123})
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_history_preserves_pagination_and_owner():
    now = datetime.now(UTC)
    row = (1, 40, "withdraw_request", "withdraw_request", now, "PAID", None, "main", "10", None, "EFHCm", "withdraw_request", "address", now, None)
    response = MagicMock()
    response.all.return_value = [row, (2, *row[1:])]
    db = _session(response)
    page = await profile_history_service.list_profile_history_page(db, global_id=123, category="withdraw", page_size=1)
    assert len(page.items) == 1 and page.items[0].id == 1 and page.next_cursor
    sql, params = db.execute.await_args.args
    assert "ORDER BY occurred_at DESC, source_rank DESC, source_id DESC" in str(sql)
    assert params == {"global_id": 123, "include_panel_purchases": False, "category": "withdraw", "cursor_ts": None, "cursor_rank": None, "cursor_id": None, "limit_plus_one": 2}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_skin_first_activation_uses_canonical_model():
    generated, cosmetics = MagicMock(), MagicMock()
    generated.scalar_one_or_none.return_value = Decimal("100")
    cosmetics.scalar_one_or_none.return_value = None
    db = _session(generated, cosmetics)
    await skins_service.activate_skin(db, owner=NonFinancialReadOwner(123, 456), skin_id=2)
    row = db.add.call_args.args[0]
    assert isinstance(row, skins_crud.UserCosmetics)
    assert row.global_id == 123 and row.active_skin_id == 2
    assert not hasattr(row, "tg_id")
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_skin_existing_activation_updates_without_insert():
    row = skins_crud.UserCosmetics(global_id=123, active_skin_id=1)
    generated, cosmetics = MagicMock(), MagicMock()
    generated.scalar_one_or_none.return_value = Decimal("100")
    cosmetics.scalar_one_or_none.return_value = row
    db = _session(generated, cosmetics)
    await skins_service.activate_skin(db, owner=NonFinancialReadOwner(123, None), skin_id=2)
    assert row.active_skin_id == 2
    db.add.assert_not_called()
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_rank_rebuild_keeps_query_order_and_commit():
    count = MagicMock()
    count.scalar_one.return_value = 4
    written = MagicMock()
    written.one.return_value = (True, 4)
    cleared = MagicMock()
    cleared.rowcount = 0
    db = _session(cleared, written, count, None, None)
    now = datetime.now(UTC)
    meta = await ranks_service._rebuild_rank_snapshot_locked(db, snapshot_at=now, hourly_claim_at=None)
    calls = db.execute.await_args_list
    assert meta.total_users == 4
    assert calls[0].args[0] is ranks_crud._SQL_CLEAR_INACTIVE
    from app.crud.temporal_energy_projection import _RANK_WRITE_SQL, _rate_params
    assert calls[1].args == (_RANK_WRITE_SQL, {"as_of": now, **_rate_params()})
    assert calls[3].args[1] == {"key": ranks_service.META_TIME_KEY, "value": now.replace(microsecond=0).isoformat()}
    assert calls[4].args[1] == {"key": ranks_service.META_TOTAL_KEY, "value": "4"}
    db.commit.assert_awaited_once()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("after", [False, True])
async def test_rank_page_uses_same_keyset_sql(after):
    db = _session(MagicMock())
    params = {"limit": 5, "pos": 2, "global_id": 123} if after else {"limit": 5}
    await ranks_crud.read_current_page(db, params, after=after)
    assert db.execute.await_args.args == (ranks_crud._SQL_PAGE_AFTER if after else ranks_crud._SQL_TOP, params)
    db.commit.assert_not_awaited()
