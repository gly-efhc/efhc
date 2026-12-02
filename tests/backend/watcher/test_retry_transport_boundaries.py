"""Watcher retry and TonAPI endpoint normalization regressions."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from app.integrations.ton_api import TonAPIClient
from app.services import watcher_service as watcher


@pytest.mark.parametrize("version", ["broken", [], {}, "1.5"])
@pytest.mark.asyncio
async def test_corrupt_transport_version_uses_exact_refetch(monkeypatch, version):
    row = ("test-hash", "from", "to", 1, "memo", 123, {
        "transport_version": version, "asset": "TON",
    })
    exact = watcher.IncomingTx("test-hash", "from", "to", 1, "memo", 123)
    refetch = AsyncMock(return_value=exact)
    manual = AsyncMock()
    monkeypatch.setattr(watcher, "_refetch_exact_incoming_tx", refetch)
    monkeypatch.setattr(watcher, "_mark_legacy_transport_pending_manual", manual)
    assert await watcher._retry_row_to_tx(AsyncMock(), row) is exact
    refetch.assert_awaited_once_with(tx_hash="test-hash", utime=123)
    manual.assert_not_awaited()


@pytest.mark.parametrize(
    "metadata",
    [
        {"asset": "TON", "amount_atomic": "123"},
        {"asset": "TON", "native_amount_atomic": "123"},
        {"asset": "TON", "native_amount_atomic": "123", "amount_atomic": "124"},
        {"asset": "JETTON", "native_amount_atomic": "0"},
        {"asset": "JETTON", "native_amount_atomic": "0", "amount_atomic": "-1"},
    ],
)
@pytest.mark.asyncio
async def test_incomplete_or_conflicting_retry_amount_uses_exact_refetch(monkeypatch, metadata):
    row = ("test-hash", "from", "to", 1, "memo", 123, {"transport_version": 2, **metadata})
    db = AsyncMock()
    refetch = AsyncMock(return_value=None)
    manual = AsyncMock()
    monkeypatch.setattr(watcher, "_refetch_exact_incoming_tx", refetch)
    monkeypatch.setattr(watcher, "_mark_legacy_transport_pending_manual", manual)

    assert await watcher._retry_row_to_tx(db, row) is None

    refetch.assert_awaited_once_with(tx_hash="test-hash", utime=123)
    manual.assert_awaited_once_with(
        db, tx_hash="test-hash", note="LEGACY_TRANSPORT_METADATA_MISSING_REFETCH_NOT_FOUND",
    )


@pytest.mark.parametrize(
    "asset,native,atomic,amount,amount_asset",
    [
        ("TON", "123", "123", Decimal("0.000000123"), Decimal("0")),
        ("JETTON", "0", "123456789123456789", Decimal("0"), Decimal("123456789123456789")),
    ],
)
@pytest.mark.asyncio
async def test_retry_preserves_exact_stored_amount(monkeypatch, asset, native, atomic, amount, amount_asset):
    meta = {
        "transport_version": 2, "asset": asset,
        "native_amount_atomic": native, "amount_atomic": atomic,
    }
    refetch = AsyncMock()
    monkeypatch.setattr(watcher, "_refetch_exact_incoming_tx", refetch)

    event = await watcher._retry_row_to_tx(
        AsyncMock(), ("test-hash", "from", "to", 1, "memo", 123, meta),
    )

    assert event.amount == amount
    assert event.amount_asset == amount_asset
    refetch.assert_not_awaited()


@pytest.mark.parametrize("count,seconds", [(1, 30), (2, 60), (5, 480),
                                               (6, 900), (1000000000, 900)])
def test_retry_backoff_is_bounded(count, seconds):
    assert watcher._retry_backoff_delay(count) == timedelta(seconds=seconds)


def test_tonapi_normalizes_before_deduplicating_fallbacks():
    client = TonAPIClient(
        base_url="https://tonapi.io",
        fallback_urls=["https://tonapi.io/", "https://tonapi.io/v2/",
                       "https://toncenter.com/api/v2",
                       "https://toncenter.com/api/v2/"],
    )
    assert client._urls == ["https://tonapi.io/v2", "https://toncenter.com/api/v2"]
