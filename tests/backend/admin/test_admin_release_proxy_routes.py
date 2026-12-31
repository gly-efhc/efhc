"""A production proxy may normalize the final slash; no redirects."""
import pytest
from app.routes import admin_panels_routes, admin_tasks_routes
from fastapi import FastAPI
from fastapi.routing import APIRoute
from starlette.routing import Match


@pytest.mark.parametrize(
    ("router", "path", "method"),
    [
        (admin_tasks_routes.router, "/api/admin/tasks", "GET"),
        (admin_tasks_routes.router, "/api/admin/tasks", "POST"),
        (admin_panels_routes.router, "/api/admin/panels", "GET"),
    ],
)
def test_proxy_normalized_route_has_same_handler(router, path, method):
    app = FastAPI()
    app.include_router(router, prefix="/api")

    def matched(route_path):
        scope = {
            "type": "http",
            "method": method,
            "path": route_path,
            "root_path": "",
        }
        return next(
            route
            for route in app.routes
            if isinstance(route, APIRoute)
            and route.matches(scope)[0] is Match.FULL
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
    assert path + "/" in app.openapi()["paths"]
    assert path not in app.openapi()["paths"]
