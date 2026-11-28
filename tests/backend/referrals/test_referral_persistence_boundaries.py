from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from app.crud import referrals_crud as crud
from app.services import referral_service as svc


def _sql(stmt):
    return str(stmt.compile(dialect=postgresql.dialect(),
                            compile_kwargs={"literal_binds": True}))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exists", "assigned", "maximum", "legacy", "expected"),
    [(False, None, 3, 5, None), (True, 8, 3, 5, 8),
     (True, None, 3, 5, 6), (True, None, 7, 5, 8),
     (True, None, 10000, 0, None)],
)
async def test_reward_slot_keeps_lock_order_and_policy(
    exists, assigned, maximum, legacy, expected, monkeypatch,
):
    monkeypatch.setattr(svc, "REF_MAX_ACTIVE_FOR_UNIT_BONUS", 10000)
    link = SimpleNamespace(unit_reward_no=assigned) if exists else None
    rows = MagicMock()
    rows.scalar_one_or_none.return_value = link
    db = MagicMock()
    db.execute = AsyncMock(side_effect=[None, rows])
    db.scalar = AsyncMock(side_effect=[maximum, legacy])
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    assert await svc._reserve_direct_reward_slot(
        db, inviter_global_id=123, buyer_global_id=456,
    ) == expected
    lock, read = db.execute.await_args_list
    assert str(lock.args[0]) == (
        "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"
    )
    assert lock.args[1] == {"lock_key": "efhc.referral.unit:123"}
    query = _sql(read.args[0])
    assert "FOR UPDATE" in query
    assert "inviter_global_id = 123" in query
    assert "invitee_global_id = 456" in query
    assert "activated_at IS NOT NULL" in query
    if exists and assigned is None:
        assert db.scalar.await_count == 2
        assert "max(" in _sql(db.scalar.await_args_list[0].args[0])
        credit = _sql(db.scalar.await_args_list[1].args[0])
        assert "direction = 'credit'" in credit
        assert "balance_type = 'bonus'" in credit
        assert "reason = 'referral_active_unit'" in credit
        if expected is not None:
            assert link.unit_reward_no == expected
            db.flush.assert_awaited_once()
        else:
            db.flush.assert_not_awaited()
    else:
        db.scalar.assert_not_awaited()
        db.flush.assert_not_awaited()
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("locked", [False, True])
async def test_verified_provider_lookup_preserves_predicates(locked):
    db = AsyncMock()
    await crud.read_verified_identity_id(
        db, provider="telegram", provider_tenant="default",
        provider_subject="42", status="active", for_update=locked,
    )
    sql = _sql(db.scalar.await_args.args[0])
    for predicate in ("provider = 'telegram'", "provider_tenant = 'default'",
                      "provider_subject = '42'", "status = 'active'",
                      "is_verified IS true"):
        assert predicate in sql
    assert ("FOR UPDATE" in sql) is locked
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_reward_key_keeps_canonical_precedence():
    db = AsyncMock()
    await crud.read_existing_reward_key(
        db, canonical="current", historical_keys=["previous", "legacy"],
    )
    sql = _sql(db.scalar.await_args.args[0])
    assert "IN ('current', 'previous', 'legacy')" in sql
    assert "idempotency_key = 'current' DESC" in sql
    assert "id ASC" in sql


@pytest.mark.asyncio
async def test_referral_code_retry_keeps_savepoint_and_no_root_commit(monkeypatch):
    db = MagicMock()
    db.scalar = AsyncMock(side_effect=[123, None, "existing"])
    db.flush = AsyncMock(side_effect=IntegrityError("insert", {}, Exception()))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    monkeypatch.setattr(svc, "_generate_referral_code", lambda: "newcode")
    assert await svc.get_or_create_referral_code(db, inviter_global_id=123) == "existing"
    db.begin_nested.assert_called_once()
    db.begin_nested.return_value.__aexit__.assert_awaited_once()
    db.flush.assert_awaited_once()
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", [False, True])
async def test_onboarding_wrapper_retains_root_transaction(monkeypatch, fails):
    db = AsyncMock()
    result = svc.ReferralOnboardingResult(False, False, "existing_user_locked")
    operation = AsyncMock(side_effect=RuntimeError("failure") if fails else None,
                          return_value=result)
    monkeypatch.setattr(svc, "onboard_user_at_first_creation_in_transaction", operation)
    if fails:
        with pytest.raises(RuntimeError, match="failure"):
            await svc.onboard_user_at_first_creation(db, tg_id=42)
        db.rollback.assert_awaited_once()
        db.commit.assert_not_awaited()
    else:
        assert await svc.onboard_user_at_first_creation(db, tg_id=42) is result
        db.commit.assert_awaited_once()
        db.rollback.assert_not_awaited()
