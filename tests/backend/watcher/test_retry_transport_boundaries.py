"""Watcher retry and SDK endpoint selection regressions."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from app.integrations import ton_sdk_incoming
from app.domain.ton_provider_schedule import ProviderPassBudget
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


@pytest.mark.asyncio
@pytest.mark.parametrize("tonapi_key,center_key", [("", ""), ("synthetic-tonapi", "synthetic-toncenter")])
async def test_runtime_uses_two_sdk_readers_and_separate_credentials(
    monkeypatch, tonapi_key, center_key
):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from unittest.mock import Mock

    settings = SimpleNamespace(TON_NETWORK="mainnet")
    monkeypatch.setattr(ton_sdk_incoming, "get_settings", lambda: settings)
    resolver = AsyncMock(side_effect=lambda provider:
                         tonapi_key if provider == "tonapi" else center_key)
    monkeypatch.setattr(ton_sdk_incoming, "resolve_ton_provider_key", resolver)
    @asynccontextmanager
    async def reader1(**_kwargs):
        yield "tonapi"
    @asynccontextmanager
    async def reader2(**_kwargs):
        yield "toncenter"
    first, second = Mock(side_effect=reader1), Mock(side_effect=reader2)
    monkeypatch.setattr(ton_sdk_incoming, "open_tonapi_reader", first)
    monkeypatch.setattr(ton_sdk_incoming, "open_toncenter_reader", second)
    budget = ProviderPassBudget.start()
    async with ton_sdk_incoming.open_provider_reader("tonapi", budget=budget) as opened:
        assert opened == "tonapi"
    async with ton_sdk_incoming.open_provider_reader("toncenter", budget=budget) as opened:
        assert opened == "toncenter"
    first.assert_called_once_with(network="mainnet", api_key=tonapi_key, budget=budget)
    second.assert_called_once_with(network="mainnet", api_key=center_key, budget=budget)
    assert [call.args[0] for call in resolver.await_args_list] == ["tonapi", "toncenter"]


@pytest.mark.asyncio
async def test_unavailable_legacy_refetch_remains_retryable(monkeypatch):
    row = ("test-hash", "from", "to", 1, "memo", 123, {})
    db = AsyncMock()
    monkeypatch.setattr(watcher, "_refetch_exact_incoming_tx", AsyncMock(side_effect=TimeoutError))
    monkeypatch.setattr(watcher, "_get_inbox_retries_count", AsyncMock(return_value=2))
    manual, retry = AsyncMock(), AsyncMock()
    monkeypatch.setattr(watcher, "_mark_legacy_transport_pending_manual", manual)
    monkeypatch.setattr(watcher.crud, "mark_legacy_transport_retry", retry)
    now = watcher._now_utc()
    monkeypatch.setattr(watcher, "_now_utc", lambda: now)
    with pytest.raises(watcher.LegacyTransportRetryPending):
        await watcher._retry_row_to_tx(db, row)
    retry.assert_awaited_once_with(db, {
        "tx_hash": "test-hash", "status": watcher.STATUS_ERROR_NET,
        "note": "LEGACY_TRANSPORT_METADATA_MISSING_REFETCH_FAILED",
        "next_retry_at": now + timedelta(seconds=120),
    })
    manual.assert_not_awaited()


@pytest.mark.asyncio
async def test_retry_batch_keeps_processing_after_upstream_failure(monkeypatch):
    from unittest.mock import Mock
    db = AsyncMock()
    rows = Mock()
    rows.fetchall.return_value = [("first",), ("second",)]
    monkeypatch.setattr(watcher.crud, "read_retry_candidates", AsyncMock(return_value=rows))
    event = watcher.IncomingTx("second", "from", "to", 1, "memo", 123)
    monkeypatch.setattr(watcher, "_retry_row_to_tx", AsyncMock(
        side_effect=[watcher.LegacyTransportRetryPending(), event]))
    settle = AsyncMock(return_value=watcher.STATUS_CREDITED)
    monkeypatch.setattr(watcher, "process_incoming_tx", settle)
    assert await watcher.reprocess_unfinished_logs(db) == {
        watcher.STATUS_ERROR_NET: 1, watcher.STATUS_CREDITED: 1,
    }
    settle.assert_awaited_once_with(db, event)


@pytest.mark.asyncio
async def test_admin_retry_reports_transient_failure(monkeypatch):
    from unittest.mock import Mock
    db = AsyncMock()
    result = Mock()
    result.fetchone.return_value = ("test-hash",)
    monkeypatch.setattr(watcher.crud, "read_retry_tx", AsyncMock(return_value=result))
    monkeypatch.setattr(watcher, "_retry_row_to_tx", AsyncMock(
        side_effect=watcher.LegacyTransportRetryPending()))
    settle = AsyncMock()
    monkeypatch.setattr(watcher, "process_incoming_tx", settle)
    assert await watcher.reprocess_single_tx(db, "test-hash") == watcher.STATUS_ERROR_NET
    settle.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("settlement_status", ["credited", "already_final"])
async def test_activity_partial_provider_pass_preserves_verified_settlement(monkeypatch, settlement_status):
    """A partial scan must not discard independently verified deposits or claim full success."""
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    from app.integrations import ton_sdk_provider_pass as passes
    from app.integrations.ton_sdk_pagination import ProviderScan

    wallet = "0:" + "a" * 64
    monkeypatch.setattr(watcher, "TON_MAIN_WALLET", wallet)
    monkeypatch.setattr(watcher, "get_settings", lambda: SimpleNamespace(TON_NETWORK="mainnet"))
    monkeypatch.setattr(ton_sdk_incoming, "configured_jetton_masters", lambda: {})
    partial = passes.ProviderPass("tonapi", scans={
        "native": ProviderScan((), True, "exhausted", None),
        "jetton": ProviderScan((), False, "page_budget", 50),
    })
    assert not partial.complete_scan
    refs = [object()]

    @asynccontextmanager
    async def reader(provider, *, budget):
        if provider == "toncenter":
            raise TimeoutError("synthetic peer unavailable")
        yield object()

    monkeypatch.setattr(ton_sdk_incoming, "open_provider_reader", reader)
    monkeypatch.setattr(passes, "run_provider_pass", AsyncMock(return_value=partial))
    monkeypatch.setattr(passes, "resolve_settlement_references", AsyncMock(return_value=refs))
    settle = AsyncMock(return_value={settlement_status: 1})
    monkeypatch.setattr(watcher, "settle_sdk_verified_observations", settle)
    result = await watcher.process_incoming_payments(AsyncMock())
    assert result == {settlement_status: 1, "error_network_retry": 1}
    assert watcher.watcher_retry_error(result) == "TON_UPSTREAM_UNAVAILABLE"
    settle.assert_awaited_once()
    assert settle.await_args.args == (partial,)
    assert settle.await_args.kwargs["references"] is refs
    assert settle.await_args.kwargs["require_resolved"] is True


@pytest.mark.asyncio
async def test_submission_does_not_fall_back_to_peer_sdk(monkeypatch):
    from contextlib import asynccontextmanager
    from types import SimpleNamespace
    monkeypatch.setattr(watcher, "TON_MAIN_WALLET", "0:"+"a"*64)
    monkeypatch.setattr(watcher, "get_settings", lambda: SimpleNamespace(TON_NETWORK="mainnet"))
    monkeypatch.setattr(ton_sdk_incoming, "configured_jetton_masters", lambda: {})
    calls = []
    @asynccontextmanager
    async def reader(provider, *, budget):
        calls.append(provider)
        raise TimeoutError("synthetic provider unavailable")
        yield
    monkeypatch.setattr(ton_sdk_incoming, "open_provider_reader", reader)
    assert await watcher.process_incoming_payments(AsyncMock(), provider_only="toncenter") == {"error_network": 1}
    assert calls == ["toncenter"]
