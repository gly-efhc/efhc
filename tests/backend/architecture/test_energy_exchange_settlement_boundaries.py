from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.crud import energy_crud, exchange_crud
from app.services import energy_service as energy
from app.services import exchange_service as exchange
from app.services import shop_payment_tx_hash_lock_service as settlement
from app.services.financial_execution_window import FinancialExecutionWindowError


def _session(*results):
    db = MagicMock()
    db.execute = AsyncMock(side_effect=list(results))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.begin = AsyncMock()
    db.begin_nested = AsyncMock()
    db.in_transaction.return_value = False
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize('vip,rate', [(False, '0.00000692'), (True, '0.00000741')])
async def test_energy_checkpoint_preserves_lock_rate_and_caller_transaction(monkeypatch, vip, rate):
    monkeypatch.setattr(energy, '_rate_base', lambda: Decimal('0.00000692'))
    monkeypatch.setattr(energy, '_rate_vip', lambda: Decimal('0.00000741'))
    boundary = datetime(2026, 11, 28, tzinfo=UTC)
    owner, generated = MagicMock(), MagicMock()
    owner.fetchone.return_value = (vip,)
    generated.scalar.return_value = Decimal('0.00001234')
    db = _session(owner, generated)
    result = await energy.checkpoint_user_energy_nocommit(db, global_id=123, now_ts=boundary)
    assert result == {'global_id': 123, 'kwh_added': '0.00001234', 'checkpoint_at': boundary.isoformat()}
    lock, bulk = db.execute.await_args_list
    assert 'FOR UPDATE' in str(lock.args[0])
    assert lock.args[1] == {'global_id': 123}
    assert bulk.args == (energy_crud._BULK_GENERATE_USER_SQL, {'global_id': 123, 'now_ts': boundary, 'rate': rate})
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_vip_change_checkpoints_old_rate_before_update(monkeypatch):
    monkeypatch.setattr(energy, '_rate_base', lambda: Decimal('0.00000692'))
    boundary = datetime(2026, 11, 28, tzinfo=UTC)
    owner, generated, changed = MagicMock(), MagicMock(), MagicMock()
    owner.first.return_value = (False,)
    generated.scalar.return_value = Decimal('0.1')
    changed.rowcount = 1
    db = _session(owner, generated, changed)
    assert await energy.set_user_vip_with_energy_checkpoint(db, global_id=123, new_is_vip=True, effective_at=boundary)
    lock, bulk, update = db.execute.await_args_list
    assert 'FOR UPDATE' in str(lock.args[0])
    assert bulk.args[1]['rate'] == '0.00000692'
    assert update.args[1] == {'global_id': 123, 'flag': True, 'old_flag': False, 'now': boundary}
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_generation_batch_preserves_d8_and_commit(monkeypatch):
    now = datetime(2026, 11, 28, tzinfo=UTC)
    monkeypatch.setattr(energy, '_now_utc', lambda: now)
    monkeypatch.setattr(energy, '_rate_base', lambda: Decimal('0.00000692'))
    batch = MagicMock()
    batch.fetchall.return_value = [
        (1, 123, now - timedelta(seconds=10), now + timedelta(seconds=10), False),
        (2, 123, now - timedelta(seconds=2), now - timedelta(seconds=1), False),
        (3, 456, now - timedelta(microseconds=1), now + timedelta(seconds=10), False),
    ]
    panels, users = MagicMock(), MagicMock()
    panels.scalar_one.return_value = 3
    users.scalar_one.return_value = 1
    db = _session(batch, panels, users)
    result = await energy.generate_energy_tick(db, batch_size=7)
    assert result == {'panels_processed': 2, 'users_updated': 1, 'total_kwh_added': '0.00007612', 'partial_fallbacks': 0}
    select, panel, user = db.execute.await_args_list
    assert select.args == (energy_crud._SELECT_PANELS_BATCH_SQL, {'lim': 7})
    assert 'FOR UPDATE SKIP LOCKED' in str(select.args[0])
    assert panel.args[0] is energy_crud._UPDATE_PANELS_BATCH_SQL
    assert json.loads(panel.args[1]['rows']) == [
        {'pid': 1, 'new_ts': now.isoformat(), 'add_kwh': '0.00006920'},
        {'pid': 2, 'new_ts': (now - timedelta(seconds=1)).isoformat(), 'add_kwh': '0.00000692'},
        {'pid': 3, 'new_ts': now.isoformat(), 'add_kwh': '0E-8'},
    ]
    assert user.args[0] is energy_crud._UPDATE_USERS_BATCH_SQL
    assert json.loads(user.args[1]['rows']) == [{'add_kwh': '0.00007612', 'global_id': 123}]
    db.commit.assert_awaited_once()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_generation_batch_rejects_partial_write_and_duplicate_keys():
    count = MagicMock()
    count.scalar_one.return_value = 0
    db = _session(count)
    row = {'pid': 1, 'new_ts': datetime(2026, 11, 28, tzinfo=UTC), 'add_kwh': '0.00000001'}
    with pytest.raises(RuntimeError, match="ENERGY_PANEL_BATCH_COUNT_MISMATCH"):
        await energy_crud.update_panels_generation_batch(db, [row])
    with pytest.raises(RuntimeError, match="ENERGY_PANEL_BATCH_DUPLICATE"):
        await energy_crud.update_panels_generation_batch(db, [row, row])
    assert db.execute.await_count == 1
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('total,used,expected', [('15.5', '3.1', '12.40000000'), ('1', '2', '0')])
async def test_exchange_preview_uses_global_id_and_never_negative(total, used, expected):
    row = MagicMock()
    row.fetchone.return_value = (Decimal(total), Decimal(used))
    db = _session(row)
    result = await exchange.preview_exchange(db, global_id=123)
    assert result.available_kwh == Decimal(expected)
    assert result.max_exchangeable_kwh == Decimal(expected)
    assert result.rate_kwh_to_efhc == Decimal('1')
    assert db.execute.await_args.args[1] == {'owner': 123}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('locked', [False, True])
async def test_exchange_state_keeps_optional_lock(locked):
    db = _session(MagicMock())
    await exchange_crud.read_user_exchange_state(db, global_id=123, for_update=locked)
    stmt = db.execute.await_args.args[0]
    sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={'literal_binds': True}))
    assert 'global_id = 123' in sql
    assert ('FOR UPDATE' in sql) is locked
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['new', 'same', 'different', 'absent'])
async def test_settlement_claim_keeps_exact_identity_and_time(mode):
    trusted = datetime.now(UTC) - timedelta(minutes=2)
    first_seen = trusted + timedelta(seconds=1)
    inserted, existing = MagicMock(), MagicMock()
    inserted.rowcount = 1 if mode == 'new' else 0
    existing.mappings.return_value.first.return_value = None if mode == 'absent' else {
        'purpose': 'deposit' if mode != 'different' else 'shop', 'intent_id': 5,
        'order_id': None, 'global_id': 123, 'trusted_operation_at': trusted,
        'server_first_seen_at': first_seen,
    }
    db = _session(inserted, existing)
    claim = await settlement.claim_tx_hash_settlement(db, tx_hash='hash', purpose='deposit', global_id='0000000123', trusted_operation_at=trusted, server_first_seen_at=first_seen, intent_id=5)
    assert claim.acquired is (mode == 'new')
    assert claim.same_claim is (mode == 'same')
    assert claim.can_continue is (mode in {'new', 'same'})
    assert db.execute.await_count == (1 if mode == 'new' else 2)
    sql, params = db.execute.await_args_list[0].args
    assert 'ON CONFLICT (tx_hash) DO NOTHING' in str(sql)
    assert params['global_id'] == 123 and params['trusted_operation_at'] == trusted
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_settlement_expired_rejected_before_db_access():
    trusted = datetime.now(UTC) - timedelta(days=11)
    db = _session()
    with pytest.raises(FinancialExecutionWindowError):
        await settlement.claim_tx_hash_settlement(db, tx_hash='hash', purpose='deposit', global_id='0000000123', trusted_operation_at=trusted, server_first_seen_at=trusted)
    db.execute.assert_not_awaited()
