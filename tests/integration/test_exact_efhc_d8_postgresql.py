"""EFHC D8 deposit/withdraw and cross-service transaction regression."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import json

import pytest
from app.domain.finance.efhc_amounts import efhc_from_jetton_atomic
from app.routes.withdraw_routes import _parse_amount
from app.services import efhc_deposits_service as deposits, watcher_service as watcher
from app.services.withdraw_service import request_withdraw, cancel_withdraw
from fastapi import HTTPException
from sqlalchemy import text

AMOUNT = Decimal("10.12345678")


@pytest.mark.parametrize("atomic,decimals,expected", [
    (1012345678, 8, "10.12345678"),
    (1, 8, "0.00000001"),
    (10123456780, 9, "10.12345678"),
    (1012, 2, "10.12000000"),
])
def test_exact_jetton_atomic(atomic, decimals, expected):
    assert efhc_from_jetton_atomic(atomic, decimals) == Decimal(expected)
    assert efhc_from_jetton_atomic(atomic, decimals).as_tuple().exponent == -8


def test_precision_boundary_does_not_silently_truncate():
    with pytest.raises(ValueError, match="PRECISION"):
        efhc_from_jetton_atomic(10123456789, 9)
    with pytest.raises(HTTPException) as exc:
        _parse_amount("10.123456789")
    assert exc.value.status_code == 400
    assert _parse_amount(str(AMOUNT)) == AMOUNT


async def _owner(db, main="30", bonus="7"):
    gid = int((await db.execute(text(
        "INSERT INTO efhc_core.users (main_balance, bonus_balance) "
        "VALUES (:main, :bonus) RETURNING global_id"
    ), {"main": Decimal(main), "bonus": Decimal(bonus)})).scalar_one())
    await db.commit()
    return gid


async def _balances(db, gid):
    return tuple((await db.execute(text(
        "SELECT main_balance, bonus_balance FROM efhc_core.users WHERE global_id=:gid"
    ), {"gid": gid})).one())


async def _ledger(db, key):
    return (await db.execute(text(
        "SELECT amount, direction, global_id, system_entity FROM efhc_core.efhc_transfers_log "
        "WHERE idempotency_key IN (:key, :mirror) ORDER BY direction"
    ), {"key": key, "mirror": "mirror:" + key})).all()


async def _assert_pair(db, key, gid, user_direction):
    rows = await _ledger(db, key)
    assert len(rows) == 2
    assert all(r.amount == AMOUNT for r in rows)
    user = next(r for r in rows if r.global_id == gid)
    bank = next(r for r in rows if r.system_entity == "BANK_EFHC")
    assert user.direction == user_direction
    assert bank.direction != user_direction


@pytest.mark.asyncio
async def test_withdraw_exact_hold_replay_cancel(db_session):
    gid = await _owner(db_session)
    args = dict(global_id=gid, amount=AMOUNT, idempotency_key="d8-hold", external_address="EQ_TEST_WITHDRAW_DESTINATION")
    first = await request_withdraw(db_session, **args)
    assert first.amount == AMOUNT and first.hold_done
    assert await _balances(db_session, gid) == (Decimal("30") - AMOUNT, Decimal("7"))
    await _assert_pair(db_session, "d8-hold:hold", gid, "debit")
    await db_session.rollback()
    second = await request_withdraw(db_session, **args)
    assert second.id == first.id
    assert await _balances(db_session, gid) == (Decimal("30") - AMOUNT, Decimal("7"))
    await db_session.rollback()
    canceled = await cancel_withdraw(db_session, global_id=gid, request_id=first.id)
    assert canceled.refund_done
    assert await _balances(db_session, gid) == (Decimal("30"), Decimal("7"))


@pytest.mark.asyncio
async def test_withdraw_failed_hold_rolls_back_request_and_ledger(db_session):
    gid = await _owner(db_session, main="10")
    with pytest.raises(RuntimeError):
        await request_withdraw(db_session, global_id=gid, amount=AMOUNT,
                               idempotency_key="d8-failed-hold", external_address="EQ_TEST_WITHDRAW_DESTINATION")
    assert await _balances(db_session, gid) == (Decimal("10"), Decimal("7"))
    assert not await _ledger(db_session, "d8-failed-hold:hold")
    assert (await db_session.execute(text(
        "SELECT count(*) FROM efhc_core.withdraw_requests WHERE idempotency_key='d8-failed-hold'"
    ))).scalar_one() == 0


@pytest.mark.asyncio
async def test_admin_deposit_exact_and_caller_owned(db_session):
    gid = await _owner(db_session)
    now = datetime.now(UTC) - timedelta(seconds=2)
    meta = json.dumps({"transport_version": 2, "financial_asset": "EFHC",
                       "amount_atomic": "1012345678", "token_decimals": 8})
    await db_session.execute(text(
        "INSERT INTO efhc_core.ton_inbox_logs (tx_hash, amount, resolved_global_id, trusted_operation_at, created_at, meta) "
        "VALUES ('d8-admin', :amount, :gid, :now, :now, CAST(:meta AS jsonb))"
    ), {"amount": AMOUNT, "gid": gid, "now": now, "meta": meta})
    await db_session.commit()
    result = await deposits.process_efhc_deposit(db_session, tx_hash="d8-admin")
    assert result["ok"] and Decimal(result["amount"]) == AMOUNT
    await _assert_pair(db_session, "deposit:efhc:d8-admin", gid, "credit")
    await db_session.rollback()
    assert await _balances(db_session, gid) == (Decimal("30"), Decimal("7"))
    assert not await _ledger(db_session, "deposit:efhc:d8-admin")
    await db_session.rollback()
    result = await deposits.process_efhc_deposit(db_session, tx_hash="d8-admin")
    assert result["ok"]
    await db_session.commit()
    replay = await deposits.process_efhc_deposit(db_session, tx_hash="d8-admin")
    assert replay["detail"] == "idempotent_deposit_cache"
    assert await _balances(db_session, gid) == (Decimal("30") + AMOUNT, Decimal("7"))
    await _assert_pair(db_session, "deposit:efhc:d8-admin", gid, "credit")


@pytest.mark.asyncio
async def test_watcher_exact_credit_and_status_atomic(db_session, monkeypatch):
    gid = await _owner(db_session)
    monkeypatch.setattr(watcher, "TON_MAIN_WALLET", "0:" + "11" * 32)
    monkeypatch.setenv("EFHC_JETTON_MASTER_ADDRESS", "0:" + "33" * 32)
    monkeypatch.setenv("EFHC_JETTON_DECIMALS", "8")
    event = watcher.IncomingTx(tx_hash="d8-watcher", from_address="0:"+"22"*32,
        to_address="0:"+"11"*32, amount=Decimal("0"), memo=f"EFHC:GID:{gid:010d}",
        utime=int(datetime.now(UTC).timestamp())-2, asset="JETTON",
        jetton_master="0:"+"33"*32, amount_asset=Decimal("1012345678"))
    original = watcher._ton_log_upsert
    async def fail_final(*args, **kwargs):
        if kwargs.get("status") == watcher.STATUS_CREDITED:
            raise RuntimeError("synthetic final status failure")
        return await original(*args, **kwargs)
    monkeypatch.setattr(watcher, "_ton_log_upsert", fail_final)
    with pytest.raises(RuntimeError, match="synthetic final status"):
        await watcher.process_incoming_tx(db_session, event)
    await db_session.rollback()
    assert not await _ledger(db_session, "jetton:efhc:direct:d8-watcher")
    assert await _balances(db_session, gid) == (Decimal("30"), Decimal("7"))
    await db_session.rollback()
    monkeypatch.setattr(watcher, "_ton_log_upsert", original)
    assert await watcher.process_incoming_tx(db_session, event) == watcher.STATUS_CREDITED
    await _assert_pair(db_session, "jetton:efhc:direct:d8-watcher", gid, "credit")
    assert await watcher.process_incoming_tx(db_session, event) == "already_final"
    assert await _balances(db_session, gid) == (Decimal("30") + AMOUNT, Decimal("7"))
