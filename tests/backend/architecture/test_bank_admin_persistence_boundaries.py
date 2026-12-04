from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.crud import transactions_crud as bank_crud
from app.services import transactions_service as bank
from app.services.admin import admin_bank_service, admin_bonus_service
from app.services.admin import admin_withdrawals_service as withdrawals


def session(*results):
    db = MagicMock()
    db.execute = AsyncMock(side_effect=list(results))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


@pytest.mark.asyncio
async def test_bank_balance_lock_and_update_preserve_d8_and_no_commit():
    result = MagicMock()
    result.first.return_value = ('EFHC_MAIN', Decimal('5.12345678'))
    db = session(None, result, None)
    assert await bank.get_bank_balance(db, initial_balance=Decimal('5.123456789')) == Decimal('5.12345678')
    await bank._update_bank_balances(db, new_main=Decimal('4.123456789'), new_bonus=Decimal('0'))
    insert, read, update = db.execute.await_args_list
    assert insert.args == (bank_crud._BANK_INS_SQL, {'key': 'EFHC_MAIN', 'bal': '5.12345678'})
    assert read.args == (bank_crud._BANK_GET_SQL, {'k': 'EFHC_MAIN'})
    assert 'FOR UPDATE' in str(read.args[0])
    assert update.args == (bank_crud._BANK_UPD_SQL, {'key': 'EFHC_MAIN', 'bal': '4.12345678'})
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('system', [False, True])
async def test_bank_ledger_identity_and_idempotency(system):
    result = MagicMock()
    result.fetchone.return_value = (42,)
    db = session(result)
    identity = {'global_id': None, 'system_entity': 'BANK_EFHC'} if system else {'global_id': 123, 'system_entity': None}
    assert await bank._insert_log(db, provider_tg_id=None, amount=Decimal('1.123456789'), direction='credit', balance_type='main', reason='test', idk='key', **identity) == 42
    sql, params = db.execute.await_args.args
    assert sql is bank_crud._INSERT_LOG_SQL
    assert 'ON CONFLICT (idempotency_key)' in str(sql)
    assert params['global_id'] == identity['global_id']
    assert params['system_entity'] == identity['system_entity']
    assert params['amount'] == '1.12345678'
    assert params['idk'] == 'key'
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_bank_rejects_mixed_system_user_identity_before_db():
    db = session()
    with pytest.raises(RuntimeError, match='system_entity_must_not_have_user_identity'):
        await bank._insert_log(db, provider_tg_id=None, global_id=123, system_entity='BANK_EFHC', amount=Decimal('1'), direction='credit', balance_type='main', reason='test', idk='key')
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('conflict', [False, True])
async def test_withdraw_hash_claim_preserves_lock_and_conflict(conflict):
    tx_hash = 'ab' * 32
    supplied = tx_hash.upper()
    result = MagicMock()
    result.scalar_one_or_none.return_value = 8 if conflict else None
    db = session(None, result)
    if conflict:
        with pytest.raises(withdrawals.EfhcConflictError, match='WITHDRAWAL_TX_HASH_ALREADY_USED'):
            await withdrawals._claim_withdrawal_tx_hash(db, withdrawal_id=7, tx_hash=supplied)
    else:
        await withdrawals._claim_withdrawal_tx_hash(db, withdrawal_id=7, tx_hash=supplied)
    lock, read = db.execute.await_args_list
    assert str(lock.args[0]) == 'SELECT pg_advisory_xact_lock(hashtext(:tx_hash))'
    assert lock.args[1] == {'tx_hash': tx_hash}
    assert 'id <> :wid' in str(read.args[0])
    assert read.args[1]['wid'] == 7
    assert {tx_hash, supplied} <= set(read.args[1]['aliases'])
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_legacy_bonus_guard_remains_fail_closed():
    result = MagicMock()
    result.fetchone.return_value = None
    db = session(result)
    with pytest.raises(ValueError, match=withdrawals.LEGACY_BONUS_AWARDS_NO_ACTIVE_TABLE):
        await withdrawals._ensure_legacy_bonus_awards_table(db)
    sql, params = db.execute.await_args.args
    assert "table_name = 'bonus_awards'" in str(sql)
    assert params == {'schema': withdrawals.SCHEMA_ADMIN}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_admin_bank_history_preserves_owner_and_mirror_filters():
    result = MagicMock()
    result.fetchall.return_value = []
    db = session(result)
    assert await admin_bank_service.BankService.list_bank_user_transfers(db, global_id=123, limit=10, offset=2, sort_desc=False) == []
    sql, params = db.execute.await_args.args
    assert 'ledger.global_id = :global_id' in str(sql)
    assert "->>'mirror_for_global_id'" in str(sql)
    assert 'ledger.system_entity = :bank_entity' in str(sql)
    assert 'ORDER BY id ASC' in str(sql)
    assert params == {
        'bank_entity': 'BANK_EFHC', 'limit': 10, 'offset': 2, 'global_id': 123,
        'global_id_text': '123', 'global_id_external': '0000000123',
    }
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_bonus_summary_and_page_preserve_distinct_filter_scope():
    summary, items = MagicMock(), MagicMock()
    summary.mappings.return_value.one.return_value = {**{f'{x}_amount': Decimal('0') for x in ('total', 'tasks', 'referrals', 'manual')}, **{f'{x}_count': 0 for x in ('total', 'tasks', 'referrals', 'manual')}}
    items.mappings.return_value.all.return_value = []
    db = session(summary, items)
    activity = await admin_bonus_service.AdminBonusesService.list_activity(db, source='tasks', global_id=123, limit=10, offset=2)
    assert not activity.items and activity.summary.total_count == 0
    summary_call, items_call = db.execute.await_args_list
    assert summary_call.args[1] == {'global_id': 123, 'date_from': None, 'date_to': None}
    assert items_call.args[1] == {**summary_call.args[1], 'source': 'tasks', 'limit': 10, 'offset': 2}
    db.commit.assert_not_awaited()
