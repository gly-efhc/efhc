from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.crud import shop_crud, withdraw_crud
from app.services import shop_service, withdraw_service


def session(*results):
    db = MagicMock()
    db.execute = AsyncMock(side_effect=list(results))
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize('paid_only', [False, True])
@pytest.mark.parametrize('after_id', [None, 7])
async def test_shop_owner_order_filters(paid_only, after_id):
    result = MagicMock()
    result.mappings.return_value.all.return_value = []
    db = session(result)
    assert await shop_service.list_orders_for_owner(db, global_id=123, limit=10, paid_only=paid_only, after_id=after_id) == []
    sql, params = db.execute.await_args.args
    assert 'global_id = :global_id' in str(sql)
    assert ('id < :after_id' in str(sql)) == (after_id is not None)
    assert ('PAID_AUTO' in str(sql)) == paid_only
    assert params == {'global_id': 123, 'lim': 10, **({'after_id': 7} if after_id else {})}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_shop_admin_orders_filters():
    result = MagicMock()
    result.fetchall.return_value = []
    db = session(result)
    boundary = datetime(2026, 11, 28, tzinfo=UTC)
    assert await shop_crud.read_admin_orders(db, limit=10, status='PAID_AUTO', item_type='EFHC_PACKAGE', global_id=123, after_created_at=boundary, after_id=7) == []
    sql, params = db.execute.await_args.args
    assert 'o.global_id = :global_id' in str(sql)
    assert '(o.created_at, o.id) < (:ca, :cid)' in str(sql)
    assert params == {'st':'PAID_AUTO', 'global_id':123, 'itype':'EFHC_PACKAGE', 'ca':boundary, 'cid':7, 'lim':11}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('gid', [None, 123])
async def test_withdraw_request_owner_predicate(gid):
    result = MagicMock()
    result.fetchone.return_value = None
    db = session(result)
    with pytest.raises(ValueError, match='withdraw request not found'):
        await withdraw_service._fetch_withdraw_request(db, request_id=7, global_id=gid)
    sql, params = db.execute.await_args.args
    assert ('AND global_id = :global_id' in str(sql)) == (gid is not None)
    assert params == {'request_id':7, **({'global_id':gid} if gid else {})}
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_withdraw_idempotency_keeps_lock_and_schema():
    result = MagicMock()
    result.scalars.return_value.first.return_value = None
    db = session(None, result, None)
    await withdraw_service._idem_ensure_row(db, key='k', scope='s', request_fingerprint='f', actor_global_id=123)
    assert await withdraw_service._idem_lock_row(db, key='k') is None
    await withdraw_service._idem_mark_used(db, key='k', response_code=200, response_payload={'ok':True})
    insert, lock, update = db.execute.await_args_list
    assert f'INSERT INTO {withdraw_service.SCHEMA_ADMIN}.idempotency_key' in str(insert.args[0])
    assert 'ON CONFLICT (key) DO NOTHING' in str(insert.args[0])
    assert insert.args[1]['global_id'] == 123
    assert 'FOR UPDATE' in str(lock.args[0].compile(dialect=postgresql.dialect()))
    assert update.args[1]['rc'] == 200
    db.commit.assert_not_awaited()
    db.rollback.assert_not_awaited()


@pytest.mark.asyncio
async def test_withdraw_list_keeps_owner_cursor_and_status():
    result = MagicMock()
    result.fetchall.return_value = []
    db = session(result)
    ts = datetime(2026,11,28,tzinfo=UTC)
    assert await withdraw_crud.read_owner_requests(db, global_id=123, limit=10, status_filter='PAID', c_ts=ts, c_id=7) == []
    sql, params = db.execute.await_args.args
    assert 'WHERE global_id = :global_id' in str(sql)
    assert 'AND status = :sf' in str(sql)
    assert 'ORDER BY created_at ASC, id ASC' in str(sql)
    assert params == {'global_id':123,'lim':10,'sf':'PAID','c_ts':ts,'c_id':7}
    db.commit.assert_not_awaited()
