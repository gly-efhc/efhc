from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from app.services.admin import admin_withdrawals_service as service
from app.services.admin.admin_rbac import AdminRole, AdminUser, EFHC_SUPERADMIN_GLOBAL_ID

pytestmark = pytest.mark.asyncio
SENDER = "0:" + "ab" * 32
RECIPIENT = "0:" + "cd" * 32
RECEIPT = "ef" * 32
ADMIN = AdminUser(id=1, global_id=EFHC_SUPERADMIN_GLOBAL_ID, role=AdminRole.SUPERADMIN)


async def _claim(db, *, key: str, sender: str = SENDER, gid: int = 8000000071, admin_gid: int = ADMIN.global_id):
    await db.execute(text("""
        INSERT INTO efhc_core.users
        (global_id, username, is_vip, is_active, main_balance, bonus_balance,
         total_generated_kwh, exchanged_kwh_total, created_at, updated_at)
        VALUES (:gid, 'payout-proof-admin', false, true, 0, 0, 0, 0, NOW(), NOW())
        ON CONFLICT (global_id) DO NOTHING
    """), {"gid": admin_gid})
    await db.execute(text("""
        INSERT INTO efhc_core.users
        (global_id, username, is_vip, is_active, main_balance, bonus_balance,
         total_generated_kwh, exchanged_kwh_total, created_at, updated_at)
        VALUES (:gid, :username, false, true, 90, 0, 0, 0, NOW(), NOW())
    """), {"gid": gid, "username": f"payout-proof-{gid}"})
    wid = (await db.execute(text("""
        INSERT INTO efhc_core.withdraw_requests
        (global_id, amount, status, idempotency_key, hold_done, refund_done,
         external_address, created_at, updated_at)
        VALUES (:gid, 10, 'PENDING', :key, true, false, :recipient, NOW(), NOW())
        RETURNING id
    """), {"gid": gid, "key": key, "recipient": RECIPIENT})).scalar_one()
    await db.commit()
    return int(wid), service.WithdrawalPayoutReserveRequest(sender_wallet_address=sender)


async def _state(db, wid):
    return (await db.execute(text("""
        SELECT status, hold_done, refund_done, payout_ref, tx_hash,
               processing_idempotency_key
          FROM efhc_core.withdraw_requests WHERE id=:wid
    """), {"wid": wid})).one()


async def test_self_payout_never_gets_reservation(db_session):
    wid, req = await _claim(db_session, key="payout-self-proof", sender=RECIPIENT)
    with pytest.raises(service.EfhcConflictError, match="SELF_PAYOUT"):
        await service.WithdrawalsService.reserve_payout_attempt(
            db_session, withdrawal_id=wid, req=req, idempotency_key="reserve-self", admin=ADMIN)
    await db_session.rollback()
    row = await _state(db_session, wid)
    assert row.status == "PENDING" and row.payout_ref is None and row.processing_idempotency_key is None


@pytest.mark.parametrize("result", [None, "receipt", "provider_error"])
async def test_network_reconciliation_preserves_hold_and_uses_exact_intent(db_session, monkeypatch, result):
    wid, req = await _claim(db_session, key="payout-network-proof")
    reservation = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="reserve-network-proof", admin=ADMIN)
    assert reservation["safe_to_send"] is True
    assert 0 < int(reservation["query_id"]) < 2**64
    assert reservation["valid_until"] > 0
    replay = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="reserve-network-proof", admin=ADMIN)
    assert replay["safe_to_send"] is False
    before = await _state(db_session, wid)
    await db_session.rollback()
    if result == "receipt":
        # A changed/revoked current role cannot prevent recording an already
        # executed exact payout; reserve was authenticated earlier.
        def denied_current_role(*args, **kwargs):
            raise PermissionError("current admin role revoked")
        monkeypatch.setattr(service.RBAC, "require_role", denied_current_role)
    checkpoint = {"covered": None, "anchor": None, "cursor": None, "candidates": []}
    proof = AsyncMock(return_value=(checkpoint, (RECEIPT, "ab" * 32) if result == "receipt" else None))
    if result == "provider_error":
        proof.side_effect = RuntimeError("provider unavailable")
    monkeypatch.setattr(service, "discover_reserved_payout_receiver", proof)
    monkeypatch.setattr(service, "_deliver_withdraw_notifications_after_commit", AsyncMock())
    if result == "provider_error":
        with pytest.raises(RuntimeError, match="provider unavailable"):
            await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=wid)
        await db_session.rollback()
    else:
        await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=wid)
    after = await _state(db_session, wid)
    assert proof.await_args.kwargs["query_id"] == int(reservation["query_id"])
    assert proof.await_args.kwargs["sender"] == SENDER
    assert proof.await_args.kwargs["recipient"] == RECIPIENT
    assert proof.await_args.kwargs["amount_atomic"] == Decimal("1000000000")
    assert after.hold_done and not after.refund_done
    if result == "receipt":
        assert after.status == "PAID" and after.tx_hash == RECEIPT
        await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=wid)
        assert proof.await_count == 1
    else:
        assert after == before
    progress = (await db_session.execute(text("SELECT value FROM efhc_core.app_settings WHERE key=:key"),
        {"key": f"payout.chain.progress.{wid}.{reservation['query_id']}"})).scalar_one_or_none()
    if result is None:
        assert progress is not None
        await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=wid)
        assert proof.await_args.kwargs["progress"] == checkpoint
        assert await _state(db_session, wid) == before
    else:
        assert progress is None
    balance = (await db_session.execute(text(
        "SELECT main_balance FROM efhc_core.users WHERE global_id=8000000071"
    ))).scalar_one()
    assert balance == Decimal("90")


@pytest.mark.parametrize("operation_name", ["admin_mark_paid_operation", "admin_approve_operation"])
async def test_legacy_http_operations_cannot_finalize_payout(operation_name):
    from app.services.admin import admin_withdraw_operations_service as operations

    db = AsyncMock()
    with pytest.raises(operations.WithdrawOperationError) as exc:
        await getattr(operations, operation_name)(db, request_id=1, admin=ADMIN,
            payload={"confirmation_mode": "manual", "reason": "fixture"},
            idempotency_key="legacy")
    assert exc.value.status_code == 409
    assert exc.value.detail == "WITHDRAWAL_SCHEDULER_CONFIRMATION_ONLY"
    db.execute.assert_not_called()
    db.commit.assert_not_called()


async def test_finalized_predecessor_resume_no_gap_and_late_head(monkeypatch):
    from contextlib import asynccontextmanager
    from app.integrations import ton_sdk_payout_receipt as receipt

    root, file = "11" * 32, "22" * 32
    head = {"workchain": -1, "shard": "8000000000000000", "seqno": 10,
            "root_hash": root, "file_hash": file, "gen_utime": 200}
    def digest(n):
        return f"{n:064x}"
    rows = {digest(n): {"hash": digest(n), "lt": str(n), "now": 110 + n,
        "account": SENDER, "prev_trans_hash": digest(n - 1), "prev_trans_lt": str(n - 1)}
        for n in range(1, 8)}
    reads = []
    tip = {"n": 6}
    class Reader:
        async def native_page(self, *args, **kwargs):
            return {"transactions": []}
        async def masterchain_head(self):
            return {"last": head}
        async def historical_account_state(self, *args, **kwargs):
            return {"block_id": head, "last_transaction_id": {"hash": digest(tip["n"]), "lt": str(tip["n"])}}
        async def historical_masterchain_block(self, seqno):
            return {"blocks": [head]}
        async def exact_transaction(self, key):
            reads.append(key)
            return {"transactions": [rows[key]]} if key in rows else {"transactions": []}

    @asynccontextmanager
    async def reader(*args, **kwargs):
        yield Reader()
    monkeypatch.setattr(receipt, "open_provider_reader", reader)
    monkeypatch.setattr(receipt, "_finality_for_transaction", AsyncMock(return_value=10))
    monkeypatch.setattr(receipt, "masterchain_head_seqno", lambda *args, **kwargs: head["seqno"])
    monkeypatch.setattr(receipt, "_candidate_commitments", lambda row, **kwargs: {digest(99)} if row["lt"] == "7" else set())
    resolve = AsyncMock(return_value=RECEIPT)
    monkeypatch.setattr(receipt, "resolve_external_payout_receiver", resolve)
    original_direct = receipt.resolve_reserved_payout_receiver_direct
    direct = AsyncMock(return_value=None)
    monkeypatch.setattr(receipt, "resolve_reserved_payout_receiver_direct", direct)
    args = {"sender": SENDER, "recipient": RECIPIENT, "amount_atomic": Decimal("1000000000"),
            "query_id": 1, "issued_at": 100, "valid_until": 700, "now": 200}
    # A gap after two verified rows preserves the exact next predecessor,
    # rather than repeating the verified prefix or skipping the missing row.
    interrupted_row = rows.pop(digest(4))
    partial, match = await receipt.discover_reserved_payout_receiver(**args)
    assert match is None and partial["cursor"][:2] == [digest(4), 4]
    assert reads == [digest(6), digest(5), digest(4)]
    rows[digest(4)] = interrupted_row
    reads.clear()
    first, match = await receipt.discover_reserved_payout_receiver(**args)
    assert match is None and first["cursor"][:2] == [digest(2), 2]
    assert reads == [digest(n) for n in (6, 5, 4, 3)]
    original = rows.pop(digest(2))
    with pytest.raises(ValueError, match="missing or ambiguous"):
        await receipt.discover_reserved_payout_receiver(**args, progress=first)
    assert first["cursor"][:2] == [digest(2), 2]
    rows[digest(2)] = original
    second, match = await receipt.discover_reserved_payout_receiver(**args, progress=first)
    assert match is None and second["covered"][:2] == [digest(6), 6] and second["cursor"] is None
    assert reads[-2:] == [digest(2), digest(1)]
    head.update(seqno=11, gen_utime=201, root_hash="33" * 32, file_hash="44" * 32)
    prior_reads = len(reads)
    refreshed, match = await receipt.discover_reserved_payout_receiver(**args, progress=second)
    assert match is None and refreshed["covered"][:3] == [digest(6), 6, 11]
    assert len(reads) == prior_reads  # same last tx, no repeated chain traversal
    tip["n"] = 7  # later confirmed transfer remains eligible, not time-filtered out
    head.update(seqno=12, gen_utime=202, root_hash="55" * 32, file_hash="66" * 32)
    third, match = await receipt.discover_reserved_payout_receiver(**args, progress=refreshed)
    assert match is None  # a sender command is not the receiving transaction
    assert third["covered"][:2] == [digest(7), 7]
    assert third["candidates"] == [digest(99)]
    assert resolve.await_count == 0  # no reconstruction of the trace
    direct.return_value = RECEIPT
    checkpoint, match = await receipt.discover_reserved_payout_receiver(**args, progress=third)
    assert match == (RECEIPT, None) and checkpoint == third

    # Network's own finalized receiver transaction, exact nonce, token wallets
    # and atomic amount, not sender trace reconstruction.
    from types import SimpleNamespace
    master = receipt._address(receipt.get_settings().EFHC_JETTON_MASTER_ADDRESS)
    sender_wallet, receiver_wallet = "0:" + "11" * 32, "0:" + "22" * 32
    receiver_tx = {"account": receiver_wallet, "hash": RECEIPT, "now": 150,
        "finality": "finalized", "mc_block_seqno": 10, "emulated": False,
        "in_msg": {"source": sender_wallet, "destination": receiver_wallet,
                   "opcode": 0x178d4519, "bounced": False},
        "description": {"aborted": False, "compute_ph": {"success": True, "skipped": False}}}
    class DirectReader:
        async def jetton_wallet(self, owner, requested_master):
            assert requested_master == master
            return {"jetton_wallets": [{"owner": owner, "jetton": master,
                "address": receiver_wallet if owner == RECIPIENT else sender_wallet}]}
        async def native_page(self, account, **kwargs):
            assert account == receiver_wallet
            return {"transactions": [receiver_tx]}
    @asynccontextmanager
    async def direct_reader(*args, **kwargs):
        yield DirectReader()
    monkeypatch.setattr(receipt, "open_provider_reader", direct_reader)
    monkeypatch.setattr(receipt, "decode_jetton_body", lambda *a, **k:
        SimpleNamespace(query_id=1, atomic=1000000000, sender=SENDER))
    direct_args = {k: v for k, v in args.items() if k != "valid_until"}
    assert await original_direct(**direct_args, budget=receipt.PayoutReadBudget(receipt.monotonic())) == RECEIPT
    receiver_tx["finality"] = "pending"
    with pytest.raises(ValueError, match="finalized"):
        await original_direct(**direct_args, budget=receipt.PayoutReadBudget(receipt.monotonic()))


async def test_network_reconciliation_registered_in_existing_scheduler_only():
    from app.services.scheduler_service import SchedulerService
    from app.scheduler import withdrawals_processor

    scheduler = SchedulerService()
    scheduler.register_defaults()
    assert "withdrawals_network_reconciliation" in scheduler.registered_job_names
    assert "withdrawals_processor" not in scheduler.registered_job_names
    assert withdrawals_processor.run_network_reconciliation_once is not withdrawals_processor.run_once


async def test_duplicate_confirmed_receipt_cannot_settle_two_claims(db_session, monkeypatch):
    checkpoint = {"covered": None, "anchor": None, "cursor": None, "candidates": []}
    proof = AsyncMock(return_value=(checkpoint, (RECEIPT, "ab" * 32)))
    monkeypatch.setattr(service, "discover_reserved_payout_receiver", proof)
    monkeypatch.setattr(service, "_deliver_withdraw_notifications_after_commit", AsyncMock())
    first, req = await _claim(db_session, key="payout-duplicate-first")
    await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=first, req=req, idempotency_key="reserve-duplicate-first", admin=ADMIN)
    await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=first)
    second, req = await _claim(db_session, key="payout-duplicate-second", gid=8000000072)
    await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=second, req=req, idempotency_key="reserve-duplicate-second", admin=ADMIN)
    with pytest.raises(service.EfhcConflictError, match="ALREADY_USED"):
        await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=second)
    await db_session.rollback()
    assert (await _state(db_session, first)).status == "PAID"
    row = await _state(db_session, second)
    assert row.status == "PENDING" and row.hold_done and not row.refund_done and row.tx_hash is None


async def test_public_service_compatibility_methods_are_retired():
    db = AsyncMock()
    for method in (service.WithdrawalsService.mark_withdrawal_paid,
                   service.WithdrawalsService.approve_withdrawal):
        with pytest.raises(service.EfhcConflictError, match="SCHEDULER_CONFIRMATION_ONLY"):
            await method(db, withdrawal_id=1, req=service.WithdrawalApproveRequest(
                idempotency_key="fixture", confirmation_mode="manual", reason="fixture"), admin=ADMIN)
    db.execute.assert_not_called()
    db.commit.assert_not_called()


def _refusal(reservation):
    return {
        "wallet_outcome": "user_rejected",
        "wallet_rejection_code": 300,
        "query_id": reservation["query_id"],
        "payout_ref": reservation["payout_ref"],
        "sender_wallet_address": reservation["sender_wallet_address"],
    }


async def test_explicit_wallet_refusal_releases_only_original_attempt(db_session):
    from app.services.admin import admin_withdraw_operations_service as operations

    wid, req = await _claim(db_session, key="payout-refused")
    before = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="refused-first", admin=ADMIN)
    refusal = _refusal(before)
    out = await operations.admin_payout_evidence_operation(
        db_session, request_id=wid, admin=ADMIN, payload=refusal,
        idempotency_key="refused-first")
    result = out["result"]
    assert result["wallet_rejection_recorded"] is True
    assert result["reserved"] is False and result["safe_to_send"] is False
    assert result["query_id"] == before["query_id"]
    row = await _state(db_session, wid)
    assert row.status == "PENDING" and row.hold_done and not row.refund_done
    assert row.payout_ref is None and row.processing_idempotency_key is None and row.tx_hash is None

    # A repeated old reserve key cannot become new Send authority after clear.
    with pytest.raises(service.EfhcConflictError, match="ATTEMPT_ALREADY_USED"):
        await service.WithdrawalsService.reserve_payout_attempt(
            db_session, withdrawal_id=wid, req=req, idempotency_key="refused-first", admin=ADMIN)
    await db_session.rollback()
    second = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="refused-second", admin=ADMIN)
    assert second["safe_to_send"] is True and second["query_id"] != before["query_id"]
    new_state = await _state(db_session, wid)
    with pytest.raises(operations.WithdrawOperationError) as exc:
        await operations.admin_payout_evidence_operation(
            db_session, request_id=wid, admin=ADMIN, payload=refusal,
            idempotency_key="refused-first")
    assert exc.value.status_code == 409
    assert await _state(db_session, wid) == new_state
    audit_count = (await db_session.execute(text("""
        SELECT COUNT(*) FROM efhc_admin.admin_action_log
         WHERE action='WITHDRAWAL_PAYOUT_ATTEMPT_REJECTED'
           AND target_type='withdrawal' AND target_id=:wid
           AND details_json->'meta'->>'query_id'=:nonce
    """), {"wid": str(wid), "nonce": before["query_id"]})).scalar_one()
    assert audit_count == 1


@pytest.mark.parametrize("change, status", [
    ({"wallet_outcome": "unknown"}, 400),
    ({"wallet_rejection_code": "300"}, 400),
    ({"wallet_rejection_code": 500}, 400),
    ({"external_message_boc": "signed"}, 400),
    ({"sender_wallet_address": "0:" + "ee" * 32}, 409),
    ({"query_id": "18446744073709551616"}, 409),
])
async def test_nonmatching_wallet_refusal_never_releases(db_session, change, status):
    from app.services.admin import admin_withdraw_operations_service as operations

    wid, req = await _claim(db_session, key="payout-refused-invalid")
    reservation = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="refused-invalid", admin=ADMIN)
    before = await _state(db_session, wid)
    with pytest.raises(operations.WithdrawOperationError) as exc:
        await operations.admin_payout_evidence_operation(
            db_session, request_id=wid, admin=ADMIN,
            payload={**_refusal(reservation), **change}, idempotency_key="refused-invalid")
    assert exc.value.status_code == status
    assert await _state(db_session, wid) == before


async def test_wallet_refusal_cannot_discard_recorded_signed_message(db_session, monkeypatch):
    from app.services.admin import admin_withdraw_operations_service as operations

    wid, req = await _claim(db_session, key="payout-refused-signed")
    reservation = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="refused-signed", admin=ADMIN)
    monkeypatch.setattr(service, "external_message_commitment", lambda *args, **kwargs: "ab" * 32)
    monkeypatch.setattr(service, "_deliver_withdraw_notifications_after_commit", AsyncMock())
    forbidden_read = AsyncMock(side_effect=AssertionError("wallet success must not wait for the chain"))
    monkeypatch.setattr(service, "resolve_external_payout_receiver", forbidden_read)
    monkeypatch.setattr(service, "discover_reserved_payout_receiver", forbidden_read)
    evidence = await service.WithdrawalsService.record_payout_evidence(
        db_session, withdrawal_id=wid, admin=ADMIN, req=service.WithdrawalApproveRequest(
            idempotency_key="refused-signed", payout_ref=reservation["payout_ref"],
            sender_wallet_address=SENDER, external_message_boc="fixture", wallet_send_confirmed=True,
        ))
    assert evidence["status"] == "PAID" and evidence["safe_to_send"] is False
    assert evidence["tx_hash"] is None  # the signed message is not a recipient tx hash
    await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=wid)
    assert (await _state(db_session, wid)).status == "PAID"
    forbidden_read.assert_not_called()
    replay = await service.WithdrawalsService.record_payout_evidence(
        db_session, withdrawal_id=wid, admin=ADMIN, req=service.WithdrawalApproveRequest(
            idempotency_key="refused-signed", payout_ref=reservation["payout_ref"],
            sender_wallet_address=SENDER, external_message_boc="fixture", wallet_send_confirmed=True))
    assert replay["status"] == "PAID"
    before = await _state(db_session, wid)
    refusal = {**_refusal(reservation), "payout_ref": before.payout_ref}
    with pytest.raises(operations.WithdrawOperationError) as exc:
        await operations.admin_payout_evidence_operation(
            db_session, request_id=wid, admin=ADMIN, payload=refusal,
            idempotency_key="refused-signed")
    assert exc.value.status_code == 409
    assert await _state(db_session, wid) == before


@pytest.mark.parametrize("test_owner", [False, True])
async def test_pre_dispatch_rollback_releases_exact_attempt_without_wallet_refusal(db_session, monkeypatch, test_owner):
    from app.services.admin import admin_withdraw_operations_service as operations

    admin = ADMIN
    if test_owner:
        admin = AdminUser(id=0, global_id=16003, role=AdminRole.SUPERADMIN)
        original_require = service.RBAC.require_role
        original_is_superadmin = service.RBAC.is_superadmin
        monkeypatch.setattr(service.RBAC, "require_role",
            lambda actor, role: None if actor == admin else original_require(actor, role))
        monkeypatch.setattr(service.RBAC, "is_superadmin",
            lambda actor: actor == admin or original_is_superadmin(actor))
    wid, req = await _claim(db_session, key="payout-not-dispatched", admin_gid=admin.global_id)
    reservation = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="not-dispatched-first", admin=admin)
    payload = _refusal(reservation)
    payload.pop("wallet_rejection_code")
    payload["wallet_outcome"] = "client_not_dispatched"
    out = await operations.admin_payout_evidence_operation(
        db_session, request_id=wid, admin=admin, payload=payload,
        idempotency_key="not-dispatched-first")
    result = out["result"]
    assert result["client_not_dispatched_recorded"] is True
    assert result["wallet_rejection_recorded"] is False
    assert result["reserved"] is False and result["safe_to_send"] is False
    row = await _state(db_session, wid)
    assert row.status == "PENDING" and row.hold_done and not row.refund_done
    assert row.payout_ref is None and row.processing_idempotency_key is None and row.tx_hash is None
    action = (await db_session.execute(text("""
        SELECT action FROM efhc_admin.admin_action_log
         WHERE target_type='withdrawal' AND target_id=:wid
           AND action='WITHDRAWAL_PAYOUT_CLIENT_NOT_DISPATCHED'
    """), {"wid": str(wid)})).scalar_one()
    assert action == "WITHDRAWAL_PAYOUT_CLIENT_NOT_DISPATCHED"
    second = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="not-dispatched-second", admin=admin)
    assert second["safe_to_send"] is True and second["query_id"] != reservation["query_id"]
    with pytest.raises(operations.WithdrawOperationError) as exc:
        await operations.admin_payout_evidence_operation(
            db_session, request_id=wid, admin=admin, payload=payload,
            idempotency_key="not-dispatched-first")
    assert exc.value.status_code == 409


@pytest.mark.parametrize("coverage", ["complete", "candidate", "unavailable"])
async def test_unknown_payout_expires_only_with_verified_absence(db_session, monkeypatch, coverage):
    from datetime import datetime, timezone
    wid, req = await _claim(db_session, key="payout-timeout")
    reservation = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="reserve-timeout", admin=ADMIN)
    before = await _state(db_session, wid)
    await db_session.rollback()
    issued = reservation["valid_until"] - 600
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(issued + 45 * 60 + 1, tz=timezone.utc)
    monkeypatch.setattr(service, "datetime", Clock)
    checkpoint = {"covered": ["11" * 32, 1, 1, "22" * 32, "33" * 32, issued + 2700],
                  "anchor": None, "cursor": None, "candidates": ["ab" * 32] if coverage == "candidate" else []}
    proof = AsyncMock(return_value=(checkpoint, None))
    if coverage == "unavailable":
        proof.side_effect = RuntimeError("provider unavailable")
    monkeypatch.setattr(service, "discover_reserved_payout_receiver", proof)
    await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=wid)
    after = await _state(db_session, wid)
    assert after.status == "PENDING" and after.hold_done and not after.refund_done and after.tx_hash is None
    if coverage == "complete":
        assert after.payout_ref is None and after.processing_idempotency_key is None
    else:
        assert after == before


@pytest.mark.parametrize("coverage", ["complete", "unavailable", "candidate"])
async def test_owner_requested_cancel_preserves_claim_until_verified_absence(db_session, monkeypatch, coverage):
    from datetime import datetime, timezone
    from app.services import withdraw_service
    gid = 8000000071
    wid, req = await _claim(db_session, key="payout-verified-cancel")
    reservation = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="reserve-verified-cancel", admin=ADMIN)
    before = await _state(db_session, wid)
    await db_session.rollback()
    requested = await withdraw_service.cancel_withdraw(db_session, global_id=gid, request_id=wid)
    assert requested.status == "PENDING" and requested.cancel_requested
    assert await _state(db_session, wid) == before
    await db_session.rollback()
    repeated = await withdraw_service.cancel_withdraw(db_session, global_id=gid, request_id=wid)
    assert repeated.cancel_requested and repeated.status == "PENDING"
    with pytest.raises(service.EfhcConflictError, match="WITHDRAWAL_CANCEL_REQUESTED"):
        await service.WithdrawalsService.reserve_payout_attempt(
            db_session, withdrawal_id=wid, req=req, idempotency_key="another-reserve", admin=ADMIN)
    await db_session.rollback()
    issued = reservation["valid_until"] - 600

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(issued + 2701, tz=timezone.utc)

    monkeypatch.setattr(service, "datetime", Clock)
    checkpoint = {"covered": ["11" * 32, 1, 1, "22" * 32, "33" * 32, issued + 2700],
                  "anchor": None, "cursor": None,
                  "candidates": ["ab" * 32] if coverage == "candidate" else []}
    proof = AsyncMock(return_value=(checkpoint, None))
    if coverage == "unavailable":
        proof.side_effect = RuntimeError("provider unavailable")
    monkeypatch.setattr(service, "discover_reserved_payout_receiver", proof)
    await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=wid)
    await withdraw_service.finalize_ready_cancellations(db_session)
    after = await _state(db_session, wid)
    balance = (await db_session.execute(text(
        "SELECT main_balance FROM efhc_core.users WHERE global_id=:gid"
    ), {"gid": gid})).scalar_one()
    if coverage == "complete":
        assert after.status == "CANCELED" and after.hold_done and after.refund_done
        assert after.payout_ref is None and after.processing_idempotency_key is None
        assert balance == Decimal("100")
        await db_session.rollback()
        await withdraw_service.finalize_ready_cancellations(db_session)
        assert (await db_session.execute(text(
            "SELECT main_balance FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one() == Decimal("100")
    else:
        assert after == before and balance == Decimal("90")


@pytest.mark.parametrize("same_owner,complete,candidate_count,prior_review", [
    (False, True, 0, False), (True, False, 0, False), (True, True, 1, False),
    (True, True, 0, False), (True, True, 0, True),
])
async def test_legacy_rekeyed_reservation_gets_read_only_network_review(
        db_session, monkeypatch, same_owner, complete, candidate_count, prior_review):
    import hashlib
    import json
    from datetime import datetime, timezone
    from app.services import withdraw_service
    wid, req = await _claim(db_session, key="legacy-owner-cancel")
    await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req, idempotency_key="legacy-reserve", admin=ADMIN)
    legacy_ref = f"wpr1:16003:123:{wid}:legacy-token"
    historical_sender = RECIPIENT if same_owner else SENDER
    await db_session.execute(text("""
        UPDATE efhc_core.withdraw_requests SET payout_ref=:ref WHERE id=:wid
    """), {"ref": legacy_ref, "wid": wid})
    await db_session.execute(text("""
        UPDATE efhc_admin.admin_action_log
           SET details_json=CAST(:details AS jsonb)
         WHERE target_type='withdrawal' AND target_id=CAST(:wid AS text)
           AND action='WITHDRAWAL_PAYOUT_ATTEMPT_RESERVED'
    """), {"wid": str(wid), "details": json.dumps({"details":
        f"payout_ref={legacy_ref}; sender_wallet={historical_sender}; recipient={RECIPIENT}; amount=10"})})
    await db_session.commit()
    before = await _state(db_session, wid)
    await db_session.rollback()
    requested = await withdraw_service.cancel_withdraw(db_session, global_id=8000000071, request_id=wid)
    assert requested.cancel_requested and requested.status == "PENDING"
    evidence = {"candidate_count": candidate_count, "candidate_hashes": [RECEIPT] if candidate_count else [],
                "indexed_window_complete": complete, "absence_proven": False, "self_payout": same_owner}
    observation = AsyncMock(return_value=evidence)
    monkeypatch.setattr(service, "observe_legacy_payout_receiver", observation)
    review_key = f"payout.legacy.review.{wid}"
    if prior_review:
        stored = {"checked_at": int(datetime.now(timezone.utc).timestamp()), "request_id": wid,
                  "reservation_digest": hashlib.sha256(legacy_ref.encode()).hexdigest(), **evidence}
        assert await service.progress_crud.compare_set_ton_provider_progress(
            db_session, review_key, None, json.dumps(stored))
        await db_session.commit()
        rows = (await service.crud.list_pending_payout_claims(db_session, {"after_id": 0, "limit": 6},
            SCHEMA_CORE=service.SCHEMA_CORE, SCHEMA_ADMIN=service.SCHEMA_ADMIN)).fetchall()
        assert wid in [int(row.id) for row in rows]
        await db_session.rollback()
    result = await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=wid)
    eligible = same_owner and complete and candidate_count == 0
    assert result["legacy_review"] and result["reserved"] is not eligible
    if prior_review:
        assert observation.await_count == 0
    else:
        assert observation.await_args.kwargs["sender"] == historical_sender
        assert observation.await_args.kwargs["recipient"] == RECIPIENT
        assert observation.await_args.kwargs["amount_atomic"] == Decimal("1000000000")
    saved = (await db_session.execute(text("SELECT value FROM efhc_core.app_settings WHERE key=:key"),
        {"key": review_key})).scalar_one()
    assert json.loads(saved)["absence_proven"] is False
    if eligible:
        state = await _state(db_session, wid)
        assert state.status == "PENDING" and state.hold_done and not state.refund_done
        assert state.payout_ref is None and state.processing_idempotency_key is None
        await db_session.rollback()
        assert await withdraw_service.finalize_ready_cancellations(db_session) == 1
        state = await _state(db_session, wid)
        assert state.status == "CANCELED" and state.refund_done
        balance = (await db_session.execute(text(
            "SELECT main_balance FROM efhc_core.users WHERE global_id=8000000071"
        ))).scalar_one()
        assert balance == Decimal("100")
        audit_count = (await db_session.execute(text("""
            SELECT count(*) FROM efhc_admin.admin_action_log
            WHERE action='WITHDRAWAL_LEGACY_SELF_PAYOUT_RELEASED' AND target_id=:target
        """), {"target": str(wid)})).scalar_one()
        assert audit_count == 1
        await db_session.rollback()
        assert await withdraw_service.finalize_ready_cancellations(db_session) == 0
    else:
        assert await _state(db_session, wid) == before
        await db_session.rollback()
        await service.WithdrawalsService.reconcile_payout(db_session, withdrawal_id=wid)
        assert observation.await_count == 1


async def test_legacy_self_payout_scan_is_read_only_but_modern_self_payout_rejected(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from app.integrations import ton_sdk_payout_receipt as receipt

    master, wallet = "0:" + "12" * 32, "0:" + "34" * 32
    reader = SimpleNamespace(jetton_wallet=AsyncMock(return_value={"fixture": True}),
                             native_page=AsyncMock(return_value={"transactions": []}))

    @asynccontextmanager
    async def open_reader(*args, **kwargs):
        yield reader

    monkeypatch.setattr(receipt, "get_settings", lambda: SimpleNamespace(EFHC_JETTON_MASTER_ADDRESS=master))
    monkeypatch.setattr(receipt, "jetton_wallet_observation", lambda *args, **kwargs: wallet)
    monkeypatch.setattr(receipt, "open_provider_reader", open_reader)
    args = dict(sender=RECIPIENT, recipient=RECIPIENT, amount_atomic=Decimal("1000000000"),
                issued_at=100, now=200, budget=receipt.ProviderPassBudget.start())
    result = await receipt.observe_legacy_payout_receiver(**args)
    assert result == {"candidate_count": 0, "candidate_hashes": [], "indexed_window_complete": True,
                      "absence_proven": False, "self_payout": True}
    assert reader.jetton_wallet.await_count == 1
    assert reader.native_page.await_count == 1
    with pytest.raises(ValueError, match="self-payout"):
        await receipt.resolve_reserved_payout_receiver_direct(**args, query_id=1)
    assert reader.native_page.await_count == 1


async def test_queue_enumerates_only_reserved_claim_and_deduplicates(
    db_session, monkeypatch
):
    from app.crud import ton_verification_jobs_crud as queue
    from unittest.mock import call

    reserved, req = await _claim(db_session, key="queued-reserved")
    unreserved, _ = await _claim(
        db_session, key="queued-unreserved", gid=8000000072
    )
    await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=reserved, req=req,
        idempotency_key="queued-reservation", admin=ADMIN,
    )
    enqueue = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(queue, "enqueue", enqueue)
    forbidden = AsyncMock(side_effect=AssertionError("provider read"))
    monkeypatch.setattr(service.WithdrawalsService, "reconcile_payout",
                        forbidden)
    assert await service.enqueue_pending_payouts(db_session) == 1
    assert await service.enqueue_pending_payouts(db_session) == 0
    expected = call(
        db_session, kind="payout_verification", reference=str(reserved),
        required_provider="toncenter",
    )
    assert enqueue.await_args_list == [expected, expected]
    assert str(unreserved) != str(reserved)
    forbidden.assert_not_awaited()


async def test_tonapi_lease_cannot_discover_center_or_expire_claim(
    db_session, monkeypatch,
):
    from datetime import datetime, timezone

    wid, req = await _claim(db_session, key="queued-provider-expiry")
    reservation = await service.WithdrawalsService.reserve_payout_attempt(
        db_session, withdrawal_id=wid, req=req,
        idempotency_key="queued-provider-expiry", admin=ADMIN,
    )
    before = await _state(db_session, wid)
    await db_session.rollback()
    issued = reservation["valid_until"] - 600

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(issued + 2701, tz=timezone.utc)

    monkeypatch.setattr(service, "datetime", Clock)
    discovery = AsyncMock(side_effect=AssertionError("Center-only"))
    monkeypatch.setattr(service, "discover_reserved_payout_receiver",
                        discovery)
    result = await service.WithdrawalsService.reconcile_payout(
        db_session, withdrawal_id=wid, provider_only="tonapi",
    )
    assert result["status"] == "PENDING" and result["reserved"]
    assert await _state(db_session, wid) == before
    discovery.assert_not_awaited()
    expired = (await db_session.execute(text("""
        SELECT COUNT(*) FROM efhc_admin.admin_action_log
        WHERE target_type='withdrawal' AND target_id=:wid
          AND action='WITHDRAWAL_PAYOUT_RECONCILIATION_EXPIRED'
    """), {"wid": str(wid)})).scalar_one()
    assert expired == 0
