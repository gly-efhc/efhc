"""A production proxy may normalize the final slash; no redirects."""
import pytest
from app.deps import get_db, require_admin, require_admin_write
from app.routes import admin_panels_routes, admin_tasks_routes
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    ("router", "path", "method"),
    [
        (admin_tasks_routes.router, "/admin/tasks", "GET"),
        (admin_tasks_routes.router, "/admin/tasks", "POST"),
        (admin_panels_routes.router, "/admin/panels", "GET"),
    ],
)
def test_proxy_normalized_route_has_same_handler(router, path, method):
    def matched(route_path):
        return next(
            route
            for route in router.routes
            if isinstance(route, APIRoute)
            and route.path == route_path
            and method in route.methods
        )

    canonical = matched(path + "/")
    normalized = matched(path)
    assert canonical.endpoint is normalized.endpoint
    assert canonical.response_model is normalized.response_model
    assert canonical.status_code == normalized.status_code
    assert canonical.include_in_schema
    assert not normalized.include_in_schema
    assert [
        dep.call for dep in normalized.dependant.dependencies
    ] == [dep.call for dep in canonical.dependant.dependencies]
    assert canonical.dependant.dependencies

    app = FastAPI()
    app.include_router(router, prefix="/api")

    def deny():
        raise HTTPException(status_code=403, detail="AUTH_PROBE")

    async def no_db():
        yield None

    app.dependency_overrides[require_admin] = deny
    app.dependency_overrides[require_admin_write] = deny
    app.dependency_overrides[get_db] = no_db
    body = {
        "code": "not_created",
        "title": "Not created",
        "bonus_efhc": "0.01000000",
    }
    with TestClient(app, follow_redirects=False) as client:
        for spelling in (path, path + "/"):
            response = client.request(
                method, "/api" + spelling, json=body
            )
            assert response.status_code == 403
            assert response.json() == {"detail": "AUTH_PROBE"}
            assert "location" not in response.headers
    assert "/api" + path + "/" in app.openapi()["paths"]
    assert "/api" + path not in app.openapi()["paths"]
