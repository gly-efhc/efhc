"""Practical native Admin journal security and format check (synthetic fixtures only)."""
from __future__ import annotations

import csv
from contextlib import asynccontextmanager
import io
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app import deps
from app.routes import admin_logs_routes as routes
from app.services.admin import admin_native_log_export as native
from app.services.admin import admin_native_export_adapters as adapters
from app.services.admin.admin_rbac import AdminRole, RBAC


def test_native_admin_ticket_protected_immutable_scoped_formats(monkeypatch):
    calls = []
    selected_id = "0000000042"
    wrong_id = "0000000043"
    leak_wrong_owner = False

    async def bearer(request):
        identity = request.headers.get("Authorization")
        if identity is None:
            return None
        return SimpleNamespace(
            global_id=SimpleNamespace(value=88 if identity == "Bearer owner" else 42),
            session_id="synthetic-session",
            provider=SimpleNamespace(value="telegram"),
            provider_subject="123456",
        )

    async def admin(_db, global_id):
        assert global_id == 88
        return SimpleNamespace(
            id=1, global_id=88, tg_id=123456, role=AdminRole.SUPERADMIN,
        )

    async def batches(scope, *, row_limit, global_id):
        calls.append((scope, row_limit, global_id))
        row = [""] * len(native.export_headers(scope))
        row[0] = "1"
        row[2] = wrong_id if leak_wrong_owner else selected_id
        yield [row]

    monkeypatch.setattr(deps, "_bearer_auth_context", bearer)
    monkeypatch.setattr(RBAC, "resolve_admin", staticmethod(admin))
    monkeypatch.setattr(native, "iter_admin_log_export", batches)
    store = native._AdminDownloadStore(ttl=120, max_entries=8, max_requests=3)
    monkeypatch.setattr(routes, "DOWNLOADS", store)

    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[deps.get_db] = lambda: object()
    tickets = []
    owner = {"Authorization": "Bearer owner"}
    request = {"scope": "bank", "format": "csv", "rows": "100", "global_id": selected_id}
    with TestClient(app) as client:
        try:
            assert client.post("/admin/logs/export-ticket", json=request).status_code == 401
            assert client.post("/admin/logs/export-ticket", json=request,
                               headers={"Authorization": "Bearer other"}).status_code == 403
            assert calls == []
            assert client.post("/admin/logs/export-ticket", json={**request, "global_id": "42"},
                               headers=owner).status_code == 422
            assert client.post("/admin/logs/export-ticket", json={**request, "scope": "orders"},
                               headers=owner).status_code == 422
            assert client.post("/admin/logs/export-ticket", json={
                "scope": "vip_issuance", "format": "json", "rows": "all", "vip_status": "waiting",
            }, headers=owner).status_code == 422
            assert calls == []
            assert client.get("/admin/logs/export-download",
                              params={"download_token": "Z" * 43}).status_code == 404
            for scope in ("bank", "panels"):
                for file_format in ("csv", "json", "txt", "xlsx"):
                    response = client.post("/admin/logs/export-ticket",
                                           json={**request, "scope": scope, "format": file_format},
                                           headers=owner)
                    assert response.status_code == 200, response.text
                    assert response.headers["cache-control"] == "private, no-store"
                    grant = response.json()
                    ticket = grant["ticket"]
                    tickets.append(ticket)
                    assert len(ticket) == 43 and selected_id not in ticket
                    assert grant["filename"].startswith(f"EFHC_{scope}_global_{selected_id}_")
                    assert grant["filename"].endswith("." + file_format)
                    params = {"download_token": ticket}
                    path = "/admin/logs/export-download"
                    for _ in range(2):
                        head = client.head(path, params=params)
                        assert head.status_code == 200
                        assert head.content == b""
                    downloaded = client.get(path, params=params)
                    assert downloaded.status_code == 200
                    assert selected_id not in str(downloaded.request.url)
                    assert downloaded.headers["cache-control"] == "private, no-store"
                    assert downloaded.headers["content-disposition"] == (
                        f'attachment; filename="{grant["filename"]}"'
                    )
                    assert downloaded.headers["access-control-allow-origin"] == "https://web.telegram.org"
                    assert int(downloaded.headers["content-length"]) == len(downloaded.content)
                    if file_format == "json":
                        data = json.loads(downloaded.content)
                        assert data["global_id"] == selected_id
                        assert len(data["items"]) == 1
                        assert data["items"][0]["global_id"] == selected_id
                    elif file_format == "csv":
                        rows = list(csv.reader(io.StringIO(downloaded.content.decode("utf-8-sig"))))
                        assert rows[0] == native.export_headers(scope)
                        assert len(rows) == 2 and rows[1][2] == selected_id
                    elif file_format == "txt":
                        rows = downloaded.text.splitlines()
                        assert rows[0].split("\t") == native.export_headers(scope)
                        assert len(rows) == 2 and rows[1].split("\t")[2] == selected_id
                    else:
                        workbook = load_workbook(io.BytesIO(downloaded.content), read_only=True)
                        try:
                            rows = list(workbook.active.values)
                            assert list(rows[0]) == native.export_headers(scope)
                            assert len(rows) == 2 and rows[1][2] == selected_id
                        finally:
                            workbook.close()
                    assert wrong_id.encode() not in downloaded.content
                    assert client.get(path, params=params).content == downloaded.content
                    assert client.get(path, params=params).content == downloaded.content
                    assert client.get(path, params=params).status_code == 404
                    store.release(ticket)
                    tickets.remove(ticket)
            assert calls == [(scope, 100, 42) for scope in ("bank", "panels") for _ in range(4)]
            # The order journal has its own full scope, and payment evidence,
            # not a status blacklist, determines membership.
            @asynccontextmanager
            async def no_database():
                yield object()

            async def orders(_db, *, limit, cursor, item_type, global_id, include_export_snapshot):
                assert limit == 200 and cursor is None and item_type is None
                assert include_export_snapshot is False
                entries = [
                    (6, selected_id, "CANCELED", "2026-12-25T01:00:00+00:00"),
                    (5, wrong_id, "REJECTED", "2026-12-25T01:00:00+00:00"),
                    (4, selected_id, "CANCELED", None),
                    (3, wrong_id, "REJECTED", None),
                    (2, selected_id, "PENDING", None),
                ]
                return {"items": [
                    {"id": key, "global_id": gid, "status": state, "paid_at": paid,
                     "created_at": f"2026-12-24T00:00:0{key}+00:00"}
                    for key, gid, state, paid in entries
                    if global_id is None or int(gid) == global_id
                ], "next_cursor": None}

            monkeypatch.setattr(adapters, "db_session", no_database)
            monkeypatch.setattr(adapters, "admin_list_orders", orders)
            for scope, gid, expected in (
                ("orders", None, [("6", "CANCELED"), ("5", "REJECTED")]),
                ("user_orders", selected_id, [("6", "CANCELED")]),
            ):
                response = client.post("/admin/logs/export-ticket", json={
                    "scope": scope, "rows": "all", "format": "json", "global_id": gid,
                }, headers=owner)
                assert response.status_code == 200, response.text
                ticket = response.json()["ticket"]
                tickets.append(ticket)
                file_data = client.get("/admin/logs/export-download", params={"download_token": ticket})
                assert file_data.status_code == 200
                assert [(item["ShopOrder ID"], item["Статус"])
                        for item in file_data.json()["items"]] == expected
                store.release(ticket)
                tickets.remove(ticket)

            leak_wrong_owner = True
            assert client.post("/admin/logs/export-ticket", json=request, headers=owner).status_code == 503
            leak_wrong_owner = False
            response = client.post("/admin/logs/export-ticket", json=request, headers=owner)
            ticket = response.json()["ticket"]
            tickets.append(ticket)
            stored = store.lookup(ticket)
            assert stored is not None
            filename = stored.path
            stored.expires_at = 0
            assert client.get("/admin/logs/export-download",
                              params={"download_token": ticket}).status_code == 404
            assert not filename.exists()
        finally:
            for ticket in tickets:
                store.release(ticket)
