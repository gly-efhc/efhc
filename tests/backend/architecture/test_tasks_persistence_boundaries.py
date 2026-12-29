from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.crud import tasks_crud as crud
from app.services import tasks_service as svc


def session(*results):
    db = MagicMock()
    db.execute = AsyncMock(side_effect=list(results))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.delete = AsyncMock()
    db.begin = AsyncMock()
    db.begin_nested = AsyncMock()
    db.in_transaction.return_value = False
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize('existing', [True, False])
async def test_status_upsert_retains_update_then_insert(existing):
    row = MagicMock()
    row.first.return_value = (1,) if existing else None
    db = session(row, None)
    await svc._upsert_user_task_status(db, global_id=123, task_code='x',
                                      status='pending_check', last_completed_at=None,
                                      next_available_at=None)
    params = {'global_id': 123, 'code': 'x', 'status': 'pending_check', 'lca': None, 'naa': None}
    assert db.execute.await_args_list[0].args == (crud._SQL_UPDATE_USER_TASK_STATUS, params)
    if not existing:
        assert db.execute.await_args_list[1].args == (crud._SQL_INSERT_USER_TASK_STATUS, params)
    assert db.execute.await_count == (1 if existing else 2)
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('counts', [(1, 0, 0, 0), (0, 0, 0, 0)])
async def test_admin_delete_checks_all_history_before_mutation(counts):
    task = SimpleNamespace(id=7, code='x')
    row = MagicMock()
    row.scalar_one_or_none.return_value = task
    result = [MagicMock() for _ in counts]
    for r, n in zip(result, counts):
        r.scalar_one.return_value = n
    db = session(row, *result)
    if any(counts):
        with pytest.raises(svc.TaskDeleteBlockedError) as caught:
            await svc.admin_delete_task(db, 7)
        assert caught.value.blockers == dict(zip(('submissions', 'user_status', 'bonus_log', 'complete_locks'), counts))
        db.delete.assert_not_awaited()
        db.commit.assert_not_awaited()
    else:
        assert await svc.admin_delete_task(db, 7)
        db.delete.assert_awaited_once_with(task)
        db.commit.assert_awaited_once()
    assert db.execute.await_count == 5
    sql = str(db.execute.await_args_list[0].args[0].compile(dialect=postgresql.dialect()))
    assert 'FOR UPDATE' in sql


@pytest.mark.asyncio
@pytest.mark.parametrize('ad', [False, True])
async def test_completed_lock_replay_never_credits_again(monkeypatch, ad):
    lock, prior = MagicMock(), MagicMock()
    lock.fetchone.return_value = (1, 'x', True)
    prior.fetchone.return_value = (2, None, 'x', Decimal('0.1'), 'key')
    db = session(None, lock, prior)
    monkeypatch.setattr(svc, '_resolve_task_write_owner', AsyncMock(return_value=SimpleNamespace(global_id=123)))
    credit = AsyncMock(side_effect=AssertionError('duplicate credit'))
    monkeypatch.setattr(svc, '_credit_bonus_and_finalize', credit)
    args = dict(global_id=123, task_code='x', idempotency_key='key')
    if ad:
        out = await svc.confirm_ad_view_and_credit(db, **args, provider='p', provider_ref='r', bonus_efhc=Decimal('0.1'))
    else:
        out = await svc.complete_task(db, **args, proof={})
    assert out['replayed'] and out['bonus_efhc'] == Decimal('0.1')
    assert [call.args[0] for call in db.execute.await_args_list] == [crud._SQL_LOCK_UPSERT, crud._SQL_LOCK_SELECT_FOR_UPDATE, crud._SQL_SELECT_REWARD_LOG_BY_IDK]
    credit.assert_not_awaited()
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_user_status_read_preserves_owner_predicates_and_cursor(monkeypatch):
    monkeypatch.setattr(svc, '_now_utc', lambda: datetime(2026, 12, 27, tzinfo=UTC))
    result = MagicMock()
    result.all.return_value = []
    db = session(result)
    assert await svc.list_user_tasks(db, global_id=123, after_id=7, limit=20) == ([], None)
    query = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect(), compile_kwargs={'literal_binds': True}))
    assert query.count('global_id = 123') == 4
    assert 'user_notification_preferences.global_id = 123' in query
    assert "user_notification_preferences.language" in query
    assert "audience_languages" in query
    assert "jsonb_build_array" in query
    assert "@>" in query
    assert 'ad_daily_counters.global_id = 123' in query
    assert "ad_daily_counters.utc_date = '2026-12-27'" in query
    assert 'ad_daily_counters.task_code = efhc_core.tasks.code' in query
    assert 'tasks.id > 7' in query
    assert 'LIMIT 20' in query
    db.commit.assert_not_awaited()

    row = SimpleNamespace(task_id=8, id=None, submission_status=None, runtime_status='available',
                          paid=False, bonus_efhc=Decimal('0.01'), next_available_at=None,
                          task_kind='watch_ad', task_meta={'ads': {'daily_limit': 20}}, ad_daily_rewarded=1)
    result.all.return_value = [row]
    db = session(result)
    items, cursor = await svc.list_user_tasks(db, global_id=123, after_id=7, limit=20)
    assert cursor == 8
    assert items[0]['progress'] == {'ad_daily_limit': 20, 'ad_daily_rewarded': 1, 'ad_utc_date': '2026-12-27'}
    db.commit.assert_not_awaited()
