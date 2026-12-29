"""Practical native Admin journal security and format check (synthetic fixtures only)."""
from __future__ import annotations

import asyncio
import csv
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
import io
import json
from types import SimpleNamespace
from uuid import uuid4
from pathlib import Path
from zipfile import ZipFile

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.dialects import postgresql

from app import deps
from app.core.system_locks import MonetaryIdempotencyMiddleware
from app.crud.admin import admin_transfer_log_crud as transfer_crud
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
    app.add_middleware(MonetaryIdempotencyMiddleware, path_prefixes=("/admin",))
    app.dependency_overrides[deps.get_db] = lambda: object()
    tickets = []
    owner = {"Authorization": "Bearer owner"}
    request = {"scope": "bank", "format": "csv", "rows": "100", "global_id": selected_id}
    with TestClient(app) as client:
        def post_ticket(*, json, headers=None):
            return client.post("/admin/logs/export-ticket", json=json,
                               headers={**(headers or {}), "Idempotency-Key": str(uuid4())})

        try:
            for scope in ("bank", "panels", "reports", "bonuses", "referrals",
                          "withdrawals", "orders", "user_orders", "vip_issuance",
                          "deposits", "vip_map"):
                blocked = client.post("/admin/logs/export-ticket",
                                      json={**request, "scope": scope}, headers=owner)
                assert blocked.status_code == 400
                assert "Idempotency-Key header is required" in blocked.text
            assert post_ticket(json=request).status_code == 401
            assert post_ticket(json=request,
                               headers={"Authorization": "Bearer other"}).status_code == 403
            assert calls == []
            for scope in ("reports", "bonuses", "referrals", "user_orders"):
                no_owner = post_ticket(json={**request, "scope": scope, "rows": "all",
                                             "global_id": None}, headers=owner)
                assert no_owner.status_code == 422
                assert "ADMIN_LOG_EXPORT_GLOBAL_ID_REQUIRED" in no_owner.text
            assert post_ticket(json={**request, "global_id": "42"},
                               headers=owner).status_code == 422
            assert post_ticket(json={**request, "scope": "orders"},
                               headers=owner).status_code == 422
            assert post_ticket(json={
                "scope": "vip_issuance", "format": "json", "rows": "all", "vip_status": "waiting",
            }, headers=owner).status_code == 422
            assert calls == []
            assert client.get("/admin/logs/export-download",
                              params={"download_token": "Z" * 43}).status_code == 404
            for scope in ("bank", "panels"):
                for file_format in ("csv", "json", "txt", "xlsx"):
                    response = post_ticket(json={**request, "scope": scope, "format": file_format},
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

            # Reports use the deployed Admin-prefix middleware, not only the
            # naked route. A protected ticket POST must carry an idempotency key.
            now = datetime.now(UTC)

            async def report_rows(_db, *, global_id, reason, limit, before, since):
                assert global_id == selected_id and reason == "" and limit == 5000 and before is None
                assert now - timedelta(days=1) <= since <= datetime.now(UTC) - timedelta(days=1)
                entries = [
                    ("6", "bank visible-ok token=not-for-export", "user_credit", now),
                    ("5", "bank old-entry", "user_credit", now - timedelta(days=2)),
                    ("4", "task other-source", "user_credit", now),
                    ("3", "bank fail other-status", "user_credit", now),
                ]
                return SimpleNamespace(ok=True, next_cursor=None, items=[
                    SimpleNamespace(id=ident, global_id=selected_id, reason=summary,
                                    direction=direction, balance_type="main",
                                    amount="1.00000000", created_at=created.isoformat())
                    for ident, summary, direction, created in entries
                ])

            report_app = FastAPI()
            report_app.include_router(routes.router)
            report_app.add_middleware(MonetaryIdempotencyMiddleware, path_prefixes=("/admin",))
            report_app.dependency_overrides[deps.get_db] = lambda: object()
            report_request = {"scope": "reports", "format": "json", "rows": "all",
                              "global_id": selected_id, "source": "bank",
                              "severity": "success", "time": "day"}
            with monkeypatch.context() as report_patch:
                report_patch.setattr(native, "db_session", no_database)
                report_patch.setattr(native, "list_transfers", report_rows)
                with TestClient(report_app) as report_client:
                    missing_key = report_client.post("/admin/logs/export-ticket", json=report_request,
                                                     headers=owner)
                    assert missing_key.status_code == 400
                    assert "Idempotency-Key header is required" in missing_key.text
                    assert report_client.post("/admin/logs/export-ticket", json=report_request,
                                              headers={"Authorization": "Bearer other",
                                                       "Idempotency-Key": "reports-denied"}).status_code == 403
                    for file_format in ("json", "csv", "txt", "xlsx"):
                        response = report_client.post("/admin/logs/export-ticket",
                            json={**report_request, "format": file_format},
                            headers={**owner, "Idempotency-Key": f"reports-{file_format}"})
                        assert response.status_code == 200, response.text
                        grant = response.json()
                        assert grant["filename"].startswith(f"efhc-admin-safe-logs-global-{selected_id}-")
                        assert grant["filename"].endswith("." + file_format)
                        ticket = grant["ticket"]
                        tickets.append(ticket)
                        downloaded = report_client.get("/admin/logs/export-download",
                                                       params={"download_token": ticket})
                        assert downloaded.status_code == 200
                        if file_format == "json":
                            payload = downloaded.json()
                            assert payload["count"] == 1
                            assert [item["event_id"] for item in payload["items"]] == ["6"]
                            assert payload["filters"] == {"source": "Банк", "severity": "Успешные", "time": "За сутки"}
                            extracted = downloaded.text
                        elif file_format == "xlsx":
                            workbook = load_workbook(io.BytesIO(downloaded.content), read_only=True)
                            try:
                                extracted = "\n".join(str(value) for row in workbook.active.values for value in row)
                            finally:
                                workbook.close()
                        else:
                            extracted = downloaded.text
                        assert "visible-ok" in extracted
                        assert "not-for-export" not in extracted
                        assert "old-entry" not in extracted
                        assert "other-source" not in extracted
                        assert "other-status" not in extracted
                        store.release(ticket)
                        tickets.remove(ticket)

            async def orders(
                _db, *, limit, cursor, item_type, global_id,
                include_export_snapshot, paid_only,
            ):
                assert limit == 200 and cursor is None and item_type is None
                assert include_export_snapshot is False
                assert paid_only is True
                entries = [
                    (6, selected_id, "CANCELED", "2026-12-25T01:00:00+00:00"),
                    (5, wrong_id, "REJECTED", "2026-12-25T01:00:00+00:00"),
                    (4, selected_id, "CANCELED", "2026-12-25T01:00:00+00:00"),
                    (3, wrong_id, "REJECTED", None),
                    (2, selected_id, "PENDING", None),
                ]
                return {"items": [
                    {"id": key, "global_id": gid,
                     "status": state, "paid_at": paid,
                     "paid_asset": {6: "TON", 5: "USDT"}.get(key),
                     "paid_amount": {
                         6: "1.234567891", 5: "2.500000"
                     }.get(key),
                     "expected_amount": "999.00000000",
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
                response = post_ticket(json={
                    "scope": scope, "rows": "all", "format": "json", "global_id": gid,
                }, headers=owner)
                assert response.status_code == 200, response.text
                ticket = response.json()["ticket"]
                tickets.append(ticket)
                file_data = client.get("/admin/logs/export-download", params={"download_token": ticket})
                assert file_data.status_code == 200
                items = file_data.json()["items"]
                assert [(item["ShopOrder ID"], item["Статус"])
                        for item in items] == expected
                assert [(item["Способ оплаты"], item["Сумма"])
                        for item in items] == [
                    ("GRAM", "1.234567891") if oid == "6"
                    else ("USDT", "2.500000") for oid, _ in expected
                ]
                store.release(ticket)
                tickets.remove(ticket)

            leak_wrong_owner = True
            assert post_ticket(json=request, headers=owner).status_code == 503
            leak_wrong_owner = False
            response = post_ticket(json=request, headers=owner)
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


def test_report_export_query_uses_inclusive_indexed_time_bound_and_keyset():
    since = datetime(2026, 12, 27, 13, 0, tzinfo=UTC)
    before = (datetime(2026, 12, 28, 12, 0, tzinfo=UTC), 123)
    executed = []

    class CaptureQuery:
        async def execute(self, statement):
            executed.append(statement.compile(dialect=postgresql.dialect()))
            return SimpleNamespace(all=lambda: [])

    async def check():
        await transfer_crud.list_transfer_rows(
            CaptureQuery(), global_id="0000000042", reason_s="",
            limit=5000, before=before, since=since,
        )
    asyncio.run(check())
    assert len(executed) == 1
    query = executed[0]
    sql = str(query)
    assert "created_at >=" in sql
    assert "(efhc_core.efhc_transfers_log.created_at, efhc_core.efhc_transfers_log.id) <" in sql
    assert "ORDER BY efhc_core.efhc_transfers_log.created_at DESC, efhc_core.efhc_transfers_log.id DESC" in sql
    assert since in query.params.values()
    assert before[0] in query.params.values()
    assert 5001 in query.params.values()
    assert 42 in query.params.values()
    assert 123 in query.params.values()


def test_shared_journal_packaging_and_verified_bot_recipient(monkeypatch, tmp_path):
    from app.services import journal_export_delivery as delivery

    raw = tmp_path / "fixture.csv"
    source = b"owner,amount\n" + b"42,1\n" * 200_000
    raw.write_bytes(source)
    file = delivery.package_export_file(raw, "fixture.csv", "text/csv")
    assert file.filename == "fixture.csv.zip"
    assert file.media_type == "application/zip"
    assert not raw.exists()
    with ZipFile(file.path) as zipped:
        assert zipped.namelist() == ["fixture.csv"]
        assert zipped.read("fixture.csv") == source
    too_large = tmp_path / "too_large.csv"
    with too_large.open("wb") as output:
        output.truncate(delivery.MAX_EXPORT_BYTES + 1)
    with pytest.raises(delivery.ExportTooLarge):
        delivery.package_export_file(too_large, "too_large.csv", "text/csv")
    assert too_large.stat().st_size == delivery.MAX_EXPORT_BYTES + 1
    xlsx = tmp_path / "fixture.xlsx"
    from openpyxl import Workbook
    workbook = Workbook()
    workbook.active.append(["owner", "amount"])
    workbook.active.append([42, 1])
    workbook.save(xlsx)
    workbook.close()
    assert delivery.package_export_file(xlsx, "fixture.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet").path == xlsx

    @asynccontextmanager
    async def no_database():
        yield object()

    destinations = []
    async def resolve_channel(_db, *, global_id):
        destinations.append(global_id)
        return SimpleNamespace(tg_id=880123 if global_id == 88 else 420123)

    received = []
    async def transport_send(*, chat_id, document):
        received.append((chat_id, document.filename, Path(document.path).read_bytes()))
        return SimpleNamespace(chat=SimpleNamespace(id=chat_id, type="private"),
                               message_id=11, document=object())

    monkeypatch.setattr(delivery, "db_session", no_database)
    monkeypatch.setattr(delivery, "resolve_telegram_notification_channel", resolve_channel)
    monkeypatch.setattr(delivery, "get_bot", lambda: SimpleNamespace(send_document=transport_send))
    assert asyncio.run(delivery.send_export_document(88, 880123, file)) == 11
    assert received == [(880123, "fixture.csv.zip", file.path.read_bytes())]
    with pytest.raises(delivery.ExportRecipientUnavailable):
        asyncio.run(delivery.send_export_document(88, 420123, file))
    assert destinations == [88, 88]
    assert len(received) == 1
    file.path.unlink()
