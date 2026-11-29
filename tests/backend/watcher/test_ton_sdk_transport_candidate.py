"""SDK transport contract and UTC phase arithmetic, no real money or network."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.integrations.ton_sdk_transport import (
    TonapiSdkReader,
    ToncenterSdkReader,
    _network_id,
    _reject_redirect,
    _validate_timeout,
)
from app.scheduler.ton_provider_schedule import latest_due_slot


@pytest.mark.asyncio
async def test_tonapi_uses_distinct_sdk_cursor_methods():
    payload = {"operations": [{"amount": "123456789123456789"}]}
    response = Mock()
    response.model_dump.return_value = payload
    jetton = AsyncMock(return_value=response)
    native = AsyncMock(return_value=response)
    reader = TonapiSdkReader(SimpleNamespace(
        accounts=SimpleNamespace(get_account_jettons_history=jetton),
        blockchain=SimpleNamespace(get_account_transactions=native),
    ))
    assert await reader.jetton_page("address", limit=200, before_lt=123) == payload
    assert await reader.native_page("address", limit=200, before_lt=456) == payload
    jetton.assert_awaited_once_with(
        account_id="address", limit=200, before_lt=123,
    )
    native.assert_awaited_once_with(
        account_id="address", limit=200, before_lt=456, sort_order="desc",
    )
    response.model_dump.assert_called_with(mode="python", exclude_unset=True)


@pytest.mark.asyncio
async def test_toncenter_uses_v3_bounded_window_and_offset():
    response = Mock()
    response.model_dump.return_value = {"jetton_transfers": []}
    jetton = AsyncMock(return_value=response)
    native = AsyncMock(return_value=response)
    reader = ToncenterSdkReader(SimpleNamespace(v3=SimpleNamespace(
        jettons=SimpleNamespace(get_jetton_transfers=jetton),
        blockchain=SimpleNamespace(get_transactions=native),
    )))
    kwargs = dict(limit=200, offset=200, start_utime=1000, end_utime=2000)
    await reader.jetton_page("address", **kwargs)
    await reader.native_page("address", **kwargs)
    jetton.assert_awaited_once_with(
        owner_address=["address"], direction="in", sort="desc", **kwargs,
    )
    native.assert_awaited_once_with(account=["address"], sort="desc", **kwargs)


@pytest.mark.asyncio
async def test_redirect_is_rejected_before_following():
    with pytest.raises(RuntimeError, match="redirect rejected"):
        await _reject_redirect(Mock(), Mock(), Mock())


@pytest.mark.parametrize("network,network_id", [
    ("mainnet", -239), ("testnet", -3),
])
def test_network_mapping(network, network_id):
    assert _network_id(network) == network_id


def test_unknown_network_is_rejected():
    with pytest.raises(ValueError):
        _network_id("unknown")


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan")])
def test_invalid_timeout_is_rejected(timeout):
    with pytest.raises(ValueError):
        _validate_timeout(timeout)


@pytest.mark.parametrize("now,tonapi,toncenter", [
    (0, 0, None), (599, 0, None), (600, 0, 600),
    (1199, 0, 600), (1200, 1200, 600), (1800, 1200, 1800),
    (86400, 86400, 85800), (86401, 86400, 85800),
    (87000, 86400, 87000),
])
def test_independent_absolute_slots(now, tonapi, toncenter):
    assert latest_due_slot("tonapi", now) == tonapi
    assert latest_due_slot("toncenter", now) == toncenter
