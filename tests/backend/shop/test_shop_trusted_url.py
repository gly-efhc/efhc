"""Trusted deployment Shop route; no request-host or real wallet dependency."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from app.identity import shopfront_session
from app.routes import hub_routes


@pytest.mark.parametrize(("explicit", "frontend", "app", "expected"), [
    ("", "https://pages.example/efhc/", "", "https://pages.example/efhc/shop/"),
    ("", "https://app.example", "", "https://app.example/shop/"),
    ("", "", "https://app.example/base", "https://app.example/base/shop/"),
    ("https://shop.example/legacy/browser-shop/", "https://app.example", "", "https://shop.example/legacy/shop/"),
    ("https://shop.example/shop/", "", "", "https://shop.example/shop/"),
    ("https://shop.example/shop/#token=bad", "https://app.example", "", ""),
    ("https://shop.example/shop/?token=bad", "https://app.example", "", ""),
    ("https://user:password@shop.example/shop/", "https://app.example", "", ""),
    ("http://shop.example/shop/", "https://app.example", "", ""),
])
def test_trusted_shop_route(monkeypatch, explicit, frontend, app, expected):
    monkeypatch.setattr(shopfront_session, "get_settings", lambda: SimpleNamespace(
        HUB_EFHC_BUY_URL=explicit, FRONTEND_URL=frontend, APP_URL=app, env_normalized="prod",
    ))
    assert shopfront_session.trusted_shop_url() == expected
    if expected:
        origin = shopfront_session._origin(expected)
        claims = {"shop_origin": origin}
        shopfront_session._scope_origin(claims, origin, require_origin=True)
        with pytest.raises(shopfront_session.ShopSessionError):
            shopfront_session._scope_origin(claims, "https://untrusted.example", require_origin=True)
        with pytest.raises(shopfront_session.ShopSessionError):
            shopfront_session._scope_origin(claims, None, require_origin=True)


@pytest.mark.asyncio
async def test_reserved_shop_label_for_existing_link(monkeypatch):
    row = dict(id=1, code="efhc_buy", title="Old title", url="/hub/efhc-handoff",
               target_kind="backend_handoff", open_mode="same_app", sort_order=10, is_active=True)
    other = {**row, "id": 2, "code": "vip_getgems", "title": "Original VIP title"}
    monkeypatch.setattr(hub_routes, "admin_list_hub_links", AsyncMock(return_value=[row, other]))
    links = await hub_routes.hub_links(None)
    assert [(link.code, link.title) for link in links] == [("efhc_buy", "Shop"), ("vip_getgems", "Original VIP title")]
    assert row["title"] == "Old title"
