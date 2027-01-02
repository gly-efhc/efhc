"""Structural boundary: provider HTTP clients must enter the same queue."""
import ast
from pathlib import Path

import pytest


APP = Path(__file__).resolve().parents[3] / "backend" / "app"


def _call_name(node):
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


def test_provider_client_constructors_are_only_in_gated_transport():
    for file in APP.rglob("*.py"):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        calls = {_call_name(n) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        if calls & {"TonapiRestClient", "ToncenterRestClient"}:
            assert file.relative_to(APP).as_posix() == "integrations/ton_sdk_transport.py"
            assert "admit_provider_request" in calls
            assert "assert_http_ticket_current" in calls


def test_direct_provider_http_clients_have_admission_and_fence():
    # This guards provider-specific direct HTTP paths (including those
    # using configured origins), not unrelated ads/Telegram/network APIs.
    for file in APP.rglob("*.py"):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        calls = {_call_name(n) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        if not calls & {"AsyncClient", "ClientSession", "Client", "urlopen"}:
            continue
        provider_origin = any(
            isinstance(n, ast.Constant) and isinstance(n.value, str)
            and ("tonapi.io" in n.value.lower() or "toncenter.com" in n.value.lower())
            for n in ast.walk(tree)
        ) or any(
            isinstance(n, ast.Attribute)
            and n.attr in {"TON_API_BASE_URL", "TONCENTER_API_BASE_URL", "TON_API_URL"}
            for n in ast.walk(tree)
        )
        if provider_origin:
            assert "admit_provider_request" in calls, str(file.relative_to(APP))
            assert "assert_http_ticket_current" in calls, str(file.relative_to(APP))


@pytest.mark.asyncio
async def test_httpx_header_fence_prevents_second_emission_and_checks_live_lease():
    from unittest.mock import AsyncMock
    from app.core.ton_request_admission import (
        ProviderAdmissionUnavailable, httpx_header_fence,
    )
    ticket = object()
    check = AsyncMock()
    trace = httpx_header_fence(ticket, check=check)
    await trace("connection.connect_tcp.started", {})
    check.assert_not_awaited()
    await trace("http2.send_request_headers.started", {})
    check.assert_awaited_once_with(ticket)
    with pytest.raises(ProviderAdmissionUnavailable):
        await trace("http11.send_request_headers.started", {})
    check.assert_awaited_once_with(ticket)

    check.side_effect = ProviderAdmissionUnavailable("expired")
    stale = httpx_header_fence(ticket, check=check)
    with pytest.raises(ProviderAdmissionUnavailable):
        await stale("http11.send_request_headers.started", {})



@pytest.mark.asyncio
async def test_nft_legacy_tonapi_request_enters_physical_queue(monkeypatch):
    from unittest.mock import AsyncMock
    import httpx
    from app.integrations import nft_api

    ticket = object()
    admit = AsyncMock(return_value=ticket)
    fence = AsyncMock()
    observe = AsyncMock()
    monkeypatch.setattr(nft_api, "admit_provider_request", admit)
    monkeypatch.setattr(nft_api, "assert_http_ticket_current", fence)
    monkeypatch.setattr(nft_api, "record_provider_response", observe)

    class Client:
        def __init__(self, **kwargs):
            self.hooks = kwargs["event_hooks"]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def get(self, url, *, params, follow_redirects):
            assert follow_redirects is False
            request = httpx.Request("GET", url, params=params)
            for hook in self.hooks["request"]:
                await hook(request)
            await request.extensions["trace"](
                "http11.send_request_headers.started", {},
            )
            return httpx.Response(200, request=request, json={"items": []})

    monkeypatch.setattr(nft_api.httpx, "AsyncClient", Client)
    result = await nft_api._http_get_json(
        nft_api.TON_API_URL, "/nft/items",
        headers={"Authorization": "Bearer synthetic"}, params={}, tonapi=True,
    )
    assert result == {"items": []}
    admit.assert_awaited_once_with("tonapi", authenticated=True)
    assert fence.await_count == 2
    observe.assert_awaited_once_with("tonapi", 200, None, ticket=ticket)
