from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.integrations.ton_sdk_evidence import TransferObservation
from app.services import direct_deposit_verification_service as service


BANK = "0:" + "a" * 64
MASTER = "0:" + "b" * 64
PAYER = "0:" + "c" * 64


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcomes", "expected"),
    [
        ({"credited": 2}, "settled"),
        ({"already_final": 2}, "checked_no_new"),
        ({"credited": 1, "unresolved": 1}, "incomplete"),
    ],
)
async def test_direct_owner_scope_independent_settlement(
    monkeypatch, outcomes, expected
):
    now = datetime.now(UTC)
    memo = "EFHC:GID:0000000088"

    def item(byte, text, master=MASTER, proved=True):
        obs = TransferObservation(
            provider="toncenter",
            source_hash=(byte * 64),
            hash_binary=bytes.fromhex(byte * 64),
            source=PAYER,
            destination=BANK,
            master=master,
            atomic=100,
            utime=int(now.timestamp()),
            lt=1,
        )
        return {"observation": obs, "memo": text,
                "block_membership": proved}

    first = item("1", memo)
    second = item("2", memo)
    other = item("3", "EFHC:GID:0000000089")
    wrong_asset = item("4", memo, master=PAYER)
    all_items = [first, second, other, wrong_asset]
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TON_MAIN_WALLET=BANK,
        EFHC_JETTON_MASTER_ADDRESS=MASTER,
    ))

    @asynccontextmanager
    async def reader(*args, **kwargs):
        yield object()

    monkeypatch.setattr(service, "open_provider_reader", reader)

    async def provider_pass(*args, incoming_filter, **kwargs):
        assert kwargs["capabilities"] == ("jetton",)
        assert kwargs["masters"] == {"EFHC": MASTER}
        assert incoming_filter(first["observation"])
        assert not incoming_filter(wrong_asset["observation"])
        return SimpleNamespace(
            observations=all_items, errors={}, admission_closed=False,
            scans={"jetton": SimpleNamespace(exhausted=True)},
        )

    monkeypatch.setattr(service, "run_provider_pass", provider_pass)
    resolve = AsyncMock(return_value=[])
    settle = AsyncMock(return_value=outcomes)
    monkeypatch.setattr(service, "resolve_settlement_references", resolve)
    monkeypatch.setattr(
        service, "settle_sdk_verified_observations", settle
    )
    assert await service.verify_queued_direct_submission(
        88, "toncenter", submitted_at=now,
    ) == expected
    assert resolve.call_args.kwargs["observations"] == [first, second]
    assert settle.call_args.kwargs["observations"] == [first, second]
    assert settle.call_args.kwargs["require_resolved"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("complete", [True, False])
async def test_direct_no_match_is_lookup_not_payment(monkeypatch, complete):
    now = datetime.now(UTC)
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", TON_MAIN_WALLET=BANK,
        EFHC_JETTON_MASTER_ADDRESS=MASTER,
    ))

    @asynccontextmanager
    async def reader(*args, **kwargs):
        yield object()

    monkeypatch.setattr(service, "open_provider_reader", reader)
    monkeypatch.setattr(service, "run_provider_pass", AsyncMock(
        return_value=SimpleNamespace(
            observations=[], errors={}, admission_closed=False,
            scans={"jetton": SimpleNamespace(exhausted=complete)},
        )
    ))
    monkeypatch.setattr(
        service, "resolve_settlement_references",
        AsyncMock(return_value=[]),
    )
    settle = AsyncMock()
    monkeypatch.setattr(
        service, "settle_sdk_verified_observations", settle
    )
    assert await service.verify_queued_direct_submission(
        88, "toncenter", submitted_at=now,
    ) == ("checked_no_new" if complete else "incomplete")
    settle.assert_not_awaited()
