from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.integrations import ton_sdk_payout_receipt as receipt
from app.services.admin import admin_withdrawals_service as service

pytestmark = pytest.mark.asyncio
SENDER = "0:" + "ab" * 32
RECIPIENT = "0:" + "cd" * 32


def _reservation(wid, *, commitment=False):
    ref = service._build_payout_reservation_ref(
        admin_global_id=7, sender_wallet_address=SENDER,
        withdrawal_id=wid, token="a" * 16,
    )
    if commitment:
        parsed = service._parse_payout_reservation_ref(ref)
        assert parsed is not None
        return service._message_reservation_ref(parsed, "e" * 64)
    return ref


def _worker(monkeypatch, row, eligible):
    db = AsyncMock()

    @asynccontextmanager
    async def session():
        yield db

    monkeypatch.setattr(service, "db_session", session)
    monkeypatch.setattr(
        service.crud, "read_payout_reservation",
        AsyncMock(return_value=SimpleNamespace(fetchone=lambda: row)),
    )
    eligibility = AsyncMock(return_value=eligible)
    monkeypatch.setattr(service, "_eligible_payout_claims", eligibility)
    reconcile = AsyncMock(return_value={"status": "PENDING"})
    monkeypatch.setattr(
        service.WithdrawalsService, "reconcile_payout", reconcile,
    )
    return eligibility, reconcile


async def test_terminal_claim_does_not_read_provider(monkeypatch):
    for status in ("PAID", "REJECTED", "CANCELED"):
        eligible, reconciliation = _worker(
            monkeypatch, SimpleNamespace(status=status), [],
        )
        assert await service.verify_queued_payout(7, "toncenter")
        eligible.assert_not_awaited()
        reconciliation.assert_not_awaited()


async def test_pending_unreserved_remains_retryable_without_network(
    monkeypatch,
):
    _, reconciliation = _worker(
        monkeypatch, SimpleNamespace(status="PENDING"), [],
    )
    assert not await service.verify_queued_payout(7, "toncenter")
    reconciliation.assert_not_awaited()


async def test_center_only_claim_never_runs_under_tonapi_lease(monkeypatch):
    row = SimpleNamespace(status="PENDING")
    claim = SimpleNamespace(
        id=7, payout_ref=_reservation(7), has_tx_hash=False,
    )
    _, reconciliation = _worker(monkeypatch, row, [claim])
    assert not await service.verify_queued_payout(7, "tonapi")
    reconciliation.assert_not_awaited()
    assert not await service.verify_queued_payout(7, "toncenter")
    assert reconciliation.await_args.kwargs["provider_only"] == "toncenter"


@pytest.mark.parametrize("provider", ["toncenter", "tonapi"])
async def test_signed_commitment_uses_only_leased_provider(
    monkeypatch, provider,
):
    row = SimpleNamespace(status="PENDING")
    claim = SimpleNamespace(id=7, payout_ref=_reservation(
        7, commitment=True,
    ), has_tx_hash=False)
    _, reconciliation = _worker(monkeypatch, row, [claim])
    assert not await service.verify_queued_payout(7, provider)
    assert reconciliation.await_args.kwargs["provider_only"] == provider
    reconciliation.return_value = {"status": "PAID"}
    assert await service.verify_queued_payout(7, provider)


@pytest.mark.parametrize("selected", ["toncenter", "tonapi"])
async def test_external_receipt_lookup_miss_never_opens_peer(
    monkeypatch, selected,
):
    opened = []

    class NotFound(Exception):
        status = 404

    class Reader:
        async def transaction_by_external_message(self, _hash):
            raise NotFound()

    @asynccontextmanager
    async def open_reader(provider, *, budget):
        opened.append(provider)
        yield Reader()

    monkeypatch.setattr(receipt, "open_provider_reader", open_reader)
    assert await receipt.resolve_external_payout_receiver(
        message_hash="a" * 64, sender=SENDER, recipient=RECIPIENT,
        amount_atomic=Decimal(1), provider_only=selected,
    ) is None
    assert opened == [selected]


async def test_stored_receipt_can_use_selected_tonapi_exact_proof(
    monkeypatch,
):
    row = SimpleNamespace(status="PENDING")
    claim = SimpleNamespace(
        id=7, payout_ref=_reservation(7), has_tx_hash=True,
    )
    _, reconciliation = _worker(monkeypatch, row, [claim])
    assert not await service.verify_queued_payout(7, "tonapi")
    assert reconciliation.await_args.kwargs["provider_only"] == "tonapi"


async def test_unknown_status_never_completes_verification(monkeypatch):
    eligible, reconciliation = _worker(
        monkeypatch, SimpleNamespace(status="UNKNOWN"), [],
    )
    assert not await service.verify_queued_payout(7, "toncenter")
    eligible.assert_not_awaited()
    reconciliation.assert_not_awaited()
