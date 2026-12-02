from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql

from app.crud.admin import admin_stats_crud as crud
from app.services.admin.admin_stats_service import (
    _required_active_from_metadata,
)


def _sql(stmt) -> str:
    return str(stmt.compile(
        dialect=postgresql.dialect(),
        compile_kwargs={"literal_binds": True},
    ))


@pytest.mark.asyncio
async def test_referral_stats_query_uses_current_model():
    db = AsyncMock()
    await crud.referral_count(db)
    sql = _sql(db.execute.await_args.args[0])
    assert "efhc_core.referral_links" in sql
    assert "{SCHEMA_REF}" not in sql
    assert " AS cnt" in sql
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "reason"),
    [
        (crud.direct_bonus, "referral_active_unit"),
        (crud.threshold_bonus, "referral_level_bonus"),
        (crud.stream_threshold_payment_metadata, "referral_level_bonus"),
    ],
)
async def test_payment_stats_use_owner_credit_bonus_rows(query, reason):
    db = AsyncMock()
    await query(db)
    method = (
        db.stream_scalars if query is crud.stream_threshold_payment_metadata
        else db.execute
    )
    sql = _sql(method.await_args.args[0])
    assert "efhc_core.efhc_transfers_log" in sql
    assert f"reason = '{reason}'" in sql
    assert "direction = 'credit'" in sql
    assert "balance_type = 'bonus'" in sql
    assert "global_id IS NOT NULL" in sql
    assert "system_entity IS NULL" in sql
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ('{"required_active":10,"level":1}', 10),
        ('{"required_active":100,"level":2}', 100),
        ('{"level":1}', None),
        ('{"required_active":true}', None),
        ('{"required_active":"10"}', None),
        ('{"required_active":0}', None),
        ('{"required_active":-1}', None),
        ("invalid legacy metadata", None),
        ("[]", None),
        (None, None),
    ],
)
def test_threshold_uses_recorded_value_without_guessing(raw, expected):
    assert _required_active_from_metadata(raw) == expected
