"""Regression: the optional VIP journal uses a validated SQL identifier."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from app.crud import nft_check_crud


def test_vip_log_uses_canonical_table_and_bound_values():
    async def run():
        db = AsyncMock()
        params = {"global_id": 123, "old": False, "new": True}
        await nft_check_crud.insert_vip_log(db, params, table="vip_status_log")
        query, bound = db.execute.await_args.args
        assert "INSERT INTO efhc_admin.vip_status_log (" in str(query)
        assert "{table}" not in str(query)
        assert bound == params
        db.commit.assert_not_awaited()
    asyncio.run(run())


@pytest.mark.parametrize("table", ["vip_status_log; DROP TABLE x", "not_allowed"])
def test_vip_log_rejects_invalid_identifier_before_query(table):
    async def run():
        db = AsyncMock()
        with pytest.raises(ValueError):
            await nft_check_crud.insert_vip_log(db, {}, table=table)
        db.execute.assert_not_awaited()
    asyncio.run(run())
