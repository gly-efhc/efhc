from __future__ import annotations

import httpx
import pytest

from app import deps
from app.models.hub_links_models import HubLink
from app.routes import admin_hub_routes
from app.services.hub_reserved_links import RESERVED_HUB_LINKS
from fastapi import FastAPI
from sqlalchemy import select

pytestmark = pytest.mark.asyncio


async def _link(db, code: str) -> int:
    row = HubLink(
        code=code,
        title=code,
        url="https://example.invalid/hub-test",
        target_kind="external_url",
        open_mode="external_browser",
        sort_order=100,
        is_active=False,
    )
    db.add(row)
    await db.flush()
    link_id = int(row.id)
    await db.commit()
    return link_id


def _app(db, *, global_id: int = 88, role: str = "SuperAdmin") -> FastAPI:
    app = FastAPI()
    app.include_router(admin_hub_routes.router)

    async def override_db():
        yield db

    async def verified_principal():
        return deps.VerifiedAdminPrincipal(
            global_id=global_id,
            admin_id=1,
            role=role,
            is_admin=True,
            auth_source="isolated-postgresql-test",
        )

    app.dependency_overrides[admin_hub_routes.get_db] = override_db
    # Exercise the real write guard, only substitute the verified session seam.
    app.dependency_overrides[deps.require_admin_or_nft_or_key] = verified_principal
    return app


async def _codes(db) -> set[str]:
    result = await db.execute(select(HubLink.code))
    return set(result.scalars().all())


async def test_owner_deletes_custom_hub_link_once_and_replay_is_safe(db_session):
    target = await _link(db_session, "hub_delete_fixture")
    neighbor = await _link(db_session, "hub_neighbor_fixture")
    app = _app(db_session)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.delete(f"/admin/hub/links/{target}")
        assert response.status_code == 204
        assert response.content == b""
        repeat = await client.delete(f"/admin/hub/links/{target}")
        assert repeat.status_code == 204
        listing = await client.get("/admin/hub/links")
        assert listing.status_code == 200
        assert {str(row["id"]) for row in listing.json()} == {str(neighbor)}
    assert await _codes(db_session) == {"hub_neighbor_fixture"}
    assert "204" in app.openapi()["paths"]["/admin/hub/links/{link_id}"]["delete"]["responses"]


async def test_hub_delete_protects_system_support_and_owner_write_boundary(db_session):
    protected = [*RESERVED_HUB_LINKS, "support_delete_fixture"]
    protected_ids = [await _link(db_session, code) for code in protected]
    custom = await _link(db_session, "hub_forbidden_fixture")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app(db_session)),
        base_url="http://testserver",
    ) as client:
        for link_id in protected_ids:
            response = await client.delete(f"/admin/hub/links/{link_id}")
            assert response.status_code == 409
    for global_id, role in [(88, "Analyst"), (89, "SuperAdmin")]:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(
                app=_app(db_session, global_id=global_id, role=role)
            ),
            base_url="http://testserver",
        ) as client:
            response = await client.delete(f"/admin/hub/links/{custom}")
            assert response.status_code == 403
    assert await _codes(db_session) == {*protected, "hub_forbidden_fixture"}
