"""Watcher retry and TonAPI endpoint normalization regressions."""
from datetime import timedelta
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
