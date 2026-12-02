from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.crud import panels_crud
from app.services import wallets_service as wallets, panels_service as panels, nft_check_service as nft


def session(*results):
    db = MagicMock()
    db.execute = AsyncMock(side_effect=list(results))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize('gid,lease', [('0000000001', 'lease'), ('0000003001', None)])
async def test_project_wallet_lease_rejected_before_db(gid, lease):
    db = session()
    assert not await wallets._project_test_lease(db, gid, lease)
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('target', [False, True])
async def test_project_wallet_lease_preserves_test_target_and_identity_guards(target):
    target_row, lease_row = MagicMock(), MagicMock()
    target_row.scalar_one.return_value = target
    lease_row.scalar_one.return_value = True
    db = session(target_row, lease_row)
    assert await wallets._project_test_lease(db, '0000003001', 'lease') is target
    assert db.execute.await_count == (2 if target else 1)
    assert "current_setting('neon.project_id',TRUE)" in str(db.execute.await_args_list[0].args[0])
    if target:
        sql, params = db.execute.await_args_list[1].args
        assert 'guest_slot_quarantine' in str(sql)
        assert 'user_identities' in str(sql)
        assert 'admin_whitelist' in str(sql)
        assert params == {'gid': 3001, 'lease_hash': 'lease'}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_wallet_history_current_remote_contract_preserved(monkeypatch):
    history = AsyncMock(return_value=([], None))
    monkeypatch.setattr(wallets, 'list_user_transfers_desc_cursor', history)
    db = session()
    assert await wallets.list_balance_history(db, global_id='0000000123', limit=20, next_cursor='opaque') == ([], None)
    history.assert_awaited_once_with(db, global_id=123, limit=20, next_cursor='opaque')


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,op', [('active', '>'), ('archive', '<=')])
async def test_panel_page_retains_owner_expiry_cursor(kind, op):
    response = MagicMock()
    response.fetchall.return_value = []
    db = session(response)
    now = datetime(2026, 11, 29, tzinfo=UTC)
    assert await panels_crud.read_panel_page(db, global_id=123, kind=kind, server_now_utc=now, c_at=now, last_id=7, limit=20) == []
    sql = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect(), compile_kwargs={'literal_binds': True}))
    assert 'global_id = 123' in sql
    assert f'expires_at {op}' in sql
    assert 'protectively_voided' in sql
    assert 'LIMIT 21' in sql
    assert 'ORDER BY' in sql and 'DESC' in sql
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_panel_archive_preserves_skip_locked_and_caller_transaction():
    result = MagicMock()
    result.fetchall.return_value = [(1,), (2,)]
    db = session(result)
    assert await panels.archive_expired_panels(db, limit=3) == 2
    sql, params = db.execute.await_args.args
    assert 'FOR UPDATE SKIP LOCKED' in str(sql)
    assert params['lim'] == 3
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_nft_wallet_source_verified_owner_and_dedup():
    result = MagicMock()
    result.fetchall.return_value = [type('Row', (), {'wallet_address': v})() for v in ['wallet-a', 'wallet-a', 'wallet-b']]
    db = session(result)
    assert await nft.NftCheckService.get_wallets_for_user(db, 123) == ['wallet-a', 'wallet-b']
    sql, params = db.execute.await_args.args
    assert 'global_id = :global_id' in str(sql)
    assert 'proof_verified = TRUE' in str(sql).replace('true', 'TRUE')
    assert params == {'global_id': 123}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_nft_optional_cache_absence_does_not_write():
    result = MagicMock()
    result.fetchone.return_value = None
    db = session(result)
    await nft._Cache.write(db, 'wallet-a', [])
    assert db.execute.await_count == 1
    assert 'information_schema.tables' in str(db.execute.await_args.args[0])
    db.commit.assert_not_awaited()
