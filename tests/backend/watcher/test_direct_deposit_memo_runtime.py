from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.integrations.ton_memo import build_deposit_memo
from app.services import watcher_service
from app.services.watcher_service import _parse_memo


def test_direct_open_memo_is_recognized_by_watcher_parser() -> None:
    memo = build_deposit_memo(123456789)

    kind, params = _parse_memo(memo)

    assert kind == "simple_efhc"
    assert params == {"tg_id": 123456789}


def test_canonical_direct_deposit_memo_is_not_bad() -> None:
    kind, params = _parse_memo("EFHC:GID:0000000088")

    assert kind == "simple_efhc"
    assert params["global_id"] == "0000000088"


@pytest.mark.parametrize("memo", [
    "efhc:GID:0000000088",
    "EFHC:gid:0000000088",
    "EFHC:GID:000000088",
    "EFHC:GID:00000000088",
    "EFHC:GID:00000000８８",
    "EFHC:GID:0000000000",
    "EFHC:GID: 0000000088",
    "EFHC:GID:0000000088.extra",
])
def test_noncanonical_global_memo_is_bad(memo: str) -> None:
    assert _parse_memo(memo) == ("bad", {})


def test_canonical_memo_preserves_existing_outer_whitespace_normalization() -> None:
    assert _parse_memo("  EFHC:GID:0000000088\n") == (
        "simple_efhc", {"global_id": "0000000088"}
    )


def test_legacy_direct_deposit_memo_still_has_read_through_parser() -> None:
    kind, params = _parse_memo("EFHC123456789")

    assert kind == "simple_efhc"
    assert params == {"tg_id": 123456789}


def test_credited_journal_projection_does_not_replace_native_transport() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    watcher = (root / "backend/app/services/watcher_service.py").read_text()
    persistence = (root / "backend/app/crud/watcher_crud.py").read_text()
    admin = (root / "backend/app/crud/admin/admin_deposit_read_crud.py").read_text()
    assert 'credited_global_id=resolved_global_id' in watcher
    assert 'watcher_efhc_jetton_nomemo' not in watcher
    assert 'efhc_jetton_nomemo_wallet_bound' not in watcher
    assert 'credited_efhc=direct_amount' in watcher
    assert '"amount": str(d8(tx.amount))' in watcher
    assert 'resolved_global_id = COALESCE' in persistence
    assert "meta ->> 'credited_efhc'" in admin


def test_manual_credit_journal_uses_locked_row_without_replacing_transport_amount() -> None:
    from decimal import Decimal
    from types import SimpleNamespace
    from app.crud.efhc_deposits_crud import mark_materialized_deposit_credited
    import pytest
    row = SimpleNamespace(resolved_global_id=None, meta={"raw": "keep"}, amount=Decimal("0"), processed_at=None)
    mark_materialized_deposit_credited(row, global_id=123, credited_efhc="1.00000000", transport_meta={"financial_asset": "EFHC"})
    assert row.resolved_global_id == 123
    assert row.status == "credited"
    assert row.meta["credited_efhc"] == "1.00000000"
    assert row.meta["raw"] == "keep"
    assert row.amount == Decimal("0")
    with pytest.raises(RuntimeError, match="DEPOSIT_JOURNAL_OWNER_CONFLICT"):
        mark_materialized_deposit_credited(row, global_id=456, credited_efhc="1.00000000", transport_meta={})

# Addressed automatic settlement regressions. Network, DB, ledger, and
# canonical transport/time evidence are synthetic; no live transfer.
def _direct_fixture(monkeypatch, memo, *, binding="0000000042", owner="0000000088"):
    now = datetime.now(UTC)
    db = SimpleNamespace(commit=AsyncMock())
    tx = SimpleNamespace(tx_hash="fixture-hash", from_address="sender", to_address="bank",
                         memo=memo, utime=int(now.timestamp()))
    transport = SimpleNamespace(transport_kind="efhc_jetton", confirm_asset="EFHC",
                                amount_atomic=123456789, atomic_decimals=8,
                                amount_display=Decimal("1.23456789"))
    monkeypatch.setattr(watcher_service, "TON_MAIN_WALLET", "")
    monkeypatch.setattr(watcher_service, "parse_payment_intent_transport_from_tx",
                        lambda **kwargs: SimpleNamespace(decision=transport, check=SimpleNamespace(ok=True)))
    monkeypatch.setattr(watcher_service, "_ton_log_time_evidence", AsyncMock(return_value=None))
    monkeypatch.setattr(watcher_service, "_database_first_seen_now", AsyncMock(return_value=now))
    monkeypatch.setattr(watcher_service, "_ton_log_exists_final", AsyncMock(return_value=False))
    time = SimpleNamespace(allowed=True, trusted_operation_at=now, server_first_seen_at=now)
    monkeypatch.setattr(watcher_service, "validate_external_financial_execution", lambda **kwargs: time)
    log = AsyncMock()
    unmatched = AsyncMock()
    credit = AsyncMock()
    claim = AsyncMock(return_value=SimpleNamespace(can_continue=True))
    wallet = AsyncMock(return_value=None if binding is None else SimpleNamespace(global_id=binding, tg_id=None))
    resolver = AsyncMock(return_value=None if owner is None else SimpleNamespace(global_id=owner, tg_id=None))
    monkeypatch.setattr(watcher_service, "_ton_log_upsert", log)
    monkeypatch.setattr(watcher_service, "_record_unmatched_incoming", unmatched)
    monkeypatch.setattr(watcher_service, "credit_user_from_bank_nocommit", credit)
    monkeypatch.setattr(watcher_service, "claim_tx_hash_settlement", claim)
    monkeypatch.setattr(watcher_service, "_find_user_by_wallet", wallet)
    monkeypatch.setattr(watcher_service, "_find_user_by_global_id", resolver)
    return db,tx,log,unmatched,credit,claim,wallet,resolver,transport


@pytest.mark.asyncio
async def test_canonical_direct_memo_is_sole_owner_even_with_different_binding(monkeypatch):
    db,tx,log,unmatched,credit,claim,wallet,resolver,_ = _direct_fixture(monkeypatch,"EFHC:GID:0000000088")
    assert await watcher_service.process_incoming_tx(db,tx) == watcher_service.STATUS_CREDITED
    wallet.assert_not_awaited()
    resolver.assert_awaited_once_with(db,"0000000088")
    assert claim.await_args.kwargs["global_id"] == "0000000088"
    assert claim.await_args.kwargs["purpose"] == "watcher_efhc_jetton_direct"
    assert credit.await_args.kwargs["global_id"] == 88
    assert credit.await_args.kwargs["amount_efhc"] == Decimal("1.23456789")
    assert credit.await_args.kwargs["idempotency_key"] == "jetton:efhc:direct:fixture-hash"
    db.commit.assert_awaited_once()
    unmatched.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(("memo","binding"), [
    ("","0000000042"),("",None),("invalid","0000000042"),
    ("EFHC:GID:0000000000","0000000042"),("EFHC:123456789","0000000042"),
    ("EFHC123456789",None),
])
async def test_noncanonical_direct_memo_never_uses_binding_or_credits(monkeypatch,memo,binding):
    db,tx,log,unmatched,credit,claim,wallet,resolver,_ = _direct_fixture(monkeypatch,memo,binding=binding)
    assert await watcher_service.process_incoming_tx(db,tx) == watcher_service.STATUS_PENDING_MANUAL
    wallet.assert_not_awaited()
    resolver.assert_not_awaited()
    claim.assert_not_awaited()
    credit.assert_not_awaited()
    unmatched.assert_awaited_once()
    assert log.await_args.kwargs["next_retry_at"] is None
    db.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_canonical_owner_does_not_fall_back_to_sender(monkeypatch):
    db,tx,log,unmatched,credit,claim,wallet,resolver,_ = _direct_fixture(monkeypatch,"EFHC:GID:0000000088",owner=None)
    assert await watcher_service.process_incoming_tx(db,tx) == watcher_service.STATUS_PENDING_MANUAL
    wallet.assert_not_awaited()
    resolver.assert_awaited_once_with(db,"0000000088")
    claim.assert_not_awaited()
    credit.assert_not_awaited()


@pytest.mark.asyncio
async def test_shop_intent_retains_authority_before_memo_only_deposit(monkeypatch):
    db,tx,log,unmatched,credit,claim,wallet,resolver,transport = _direct_fixture(monkeypatch,"fixture-intent")
    transport.transport_kind="native_ton"
    transport.confirm_asset="TON"
    monkeypatch.setattr(watcher_service,"parse_intent_payload",lambda value:{
        "intent_id":7,"global_id":"0000000088","purpose":"shop_external","payload":value,
    })
    confirm = AsyncMock(return_value=watcher_service.STATUS_PAID_AUTO)
    notification = AsyncMock()
    monkeypatch.setattr(watcher_service,"_confirm_payment_intent",confirm)
    monkeypatch.setattr(watcher_service,"_dispatch_shop_notifications_after_settlement",notification)
    assert await watcher_service.process_incoming_tx(db,tx) == watcher_service.STATUS_PAID_AUTO
    assert confirm.await_args.kwargs["intent_id"] == 7
    assert confirm.await_args.kwargs["global_id"] == "0000000088"
    assert confirm.await_args.kwargs["observed_payer_wallet"] == "sender"
    wallet.assert_not_awaited()
    credit.assert_not_awaited()
    claim.assert_not_awaited()
    db.commit.assert_awaited_once()
    notification.assert_awaited_once_with(db)
