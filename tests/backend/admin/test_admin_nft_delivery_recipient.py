from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.admin import admin_vip_nft_service as service
from app.lib.ton_address import to_friendly_ton_address
from app.integrations.ton_sdk_transport import ToncenterSdkReader

RECIPIENT = "0:" + "ab" * 32
OTHER = "0:" + "cd" * 32
TX_ID = "ef" * 32


@pytest.mark.asyncio
async def test_nft_decision_compares_actual_provider_recipient_and_does_not_reserve(monkeypatch):
    db = MagicMock()
    db.commit = AsyncMock()
    row = {"id": 701, "global_id": 8000000071, "type": "NFT", "status": "PAID_PENDING_MANUAL",
           "extra": {"delivery_wallet_address": RECIPIENT}}
    locked = MagicMock()
    locked.mappings.return_value.first.return_value = row
    monkeypatch.setattr(service.crud, "lock_nft_order", AsyncMock(return_value=locked))
    read_db = MagicMock()
    monkeypatch.setattr(service.crud, "read_nft_order", AsyncMock(return_value=locked))

    @asynccontextmanager
    async def read_session():
        yield read_db

    monkeypatch.setattr(service, "db_session", read_session)
    proof = AsyncMock(return_value=False)
    monkeypatch.setattr(service.crud, "has_nft_order_payment_proof", proof)
    write = AsyncMock()
    monkeypatch.setattr(service.crud, "write_nft_order_decision", write)
    audit = AsyncMock()
    monkeypatch.setattr(service.AdminLogger, "write", audit)
    reader = ToncenterSdkReader(MagicMock())
    reader.trace_by_transaction = AsyncMock(return_value={"traces": [{"actions": [{
        "type": "nft_transfer", "success": True, "details": {"new_owner": OTHER}
    }]}]})

    @asynccontextmanager
    async def open_reader(**kwargs):
        yield reader

    monkeypatch.setattr(service, "open_toncenter_reader", open_reader, raising=False)
    command = {"order_id": 701, "decision": "issued", "reason": "Выдано",
               "actor_global_id": 8000000072, "delivery_tx_hash": TX_ID}
    with pytest.raises(ValueError, match="NFT_REQUEST_PAYMENT_UNPROVEN"):
        await service.decide_vip_nft_request(db, **command)
    reader.trace_by_transaction.assert_not_awaited()
    write.assert_not_awaited()
    proof.return_value = True
    with pytest.raises(ValueError, match="NFT_REQUEST_WRONG_RECIPIENT"):
        await service.decide_vip_nft_request(db, **command)
    write.assert_not_awaited()
    audit.assert_not_awaited()
    db.commit.assert_not_awaited()
    reader.trace_by_transaction.assert_awaited_once_with(TX_ID, include_actions=True)

    # An immediate corrected attempt replaces the ID, normalizing raw/friendly address formats.
    reader.trace_by_transaction.return_value = {"traces": [{"actions": [{
        "type": "nft_transfer", "success": True,
        "details": {"new_owner": to_friendly_ton_address(RECIPIENT)},
    }]}]}
    command["delivery_tx_hash"] = "aa" * 32
    result = await service.decide_vip_nft_request(db, **command)
    assert result["status"] == "APPROVED"
    write.assert_awaited_once()
    audit.assert_awaited_once()
    db.commit.assert_awaited_once()
    assert reader.trace_by_transaction.await_count == 2
