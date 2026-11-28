"""Regression guards for query conditions and ADS daily counter reservation."""
import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql

from app.crud import ads_manager_crud, reports_crud


def test_ads_counter_insert_keeps_all_values_and_conflict_guard():
    async def run():
        db = AsyncMock()
        await ads_manager_crud.ensure_daily_counter(db, 123, "watch", date(2026, 11, 29))
        stmt = db.execute.await_args.args[0]
        compiled = stmt.compile(dialect=postgresql.dialect())
        assert "ON CONFLICT (global_id, task_code, utc_date) DO NOTHING" in str(compiled)
        assert compiled.params["global_id"] == 123
        assert compiled.params["task_code"] == "watch"
        assert compiled.params["reserved_rewards"] == 0
        db.commit.assert_not_awaited()
    asyncio.run(run())


@pytest.mark.parametrize("filters", [{}, {"st": "credited"}, {"ca": "2026-11-29", "cid": 3}, {"st": "credited", "ca": "2026-11-29", "cid": 3}])
def test_ton_report_filters_are_bound_and_composable(filters):
    async def run():
        db = AsyncMock()
        params = {"lim": 51, **filters}
        await reports_crud.read_ton_logs(db, "", params)
        stmt, bound = db.execute.await_args.args
        assert ("status = :st" in str(stmt)) == ("st" in filters)
        assert ("(created_at, id) > (:ca, :cid)" in str(stmt)) == ("ca" in filters)
        assert "ORDER BY created_at ASC, id ASC LIMIT :lim" in str(stmt)
        assert bound == params
    asyncio.run(run())


def test_report_sql_identifier_and_select_separator():
    async def run():
        db = AsyncMock()
        await reports_crud.count_pending_withdrawals(db)
        assert "efhc_core.withdraw_requests" in str(db.execute.await_args.args[0])
        await reports_crud.read_top_bank_users(db, {"from_ts": "2026-11-29", "lim": 10})
        sql = str(db.execute.await_args.args[0])
        assert "AS bank_inflow," in sql
    asyncio.run(run())
