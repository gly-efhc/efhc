"""Disposable PG: exact read-only emergency inventory, no purge path."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from app import deps
from app.crud.admin import admin_retention_preview_crud as crud
from app.routes import admin_reports_routes as routes
from app.services.admin import admin_storage_status_service as storage
from fastapi import FastAPI, HTTPException
from sqlalchemy import text


@pytest.mark.asyncio
async def test_retention_preview_real_sizes_and_age_not_eligibility(
    db_session, monkeypatch,
):
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=370)
    gid = 8000000089
    await db_session.execute(text("""
        INSERT INTO efhc_core.users
          (global_id, username, is_vip, is_active, main_balance,
           bonus_balance, total_generated_kwh, exchanged_kwh_total,
           created_at, updated_at)
        VALUES (:gid, 'retention-preview', false, true, 0, 0, 0, 0,
                now(), now())
    """), {"gid": gid})
    for key, created in [
        ("old-one", cutoff - timedelta(days=1)),
        ("old-two", cutoff - timedelta(seconds=10)),
        ("recent", cutoff + timedelta(days=1)),
    ]:
        await db_session.execute(text("""
            INSERT INTO efhc_core.efhc_transfers_log
              (global_id, amount, direction, balance_type, reason,
               idempotency_key, created_at)
            VALUES (:gid, 1.23456789, 'credit', 'main',
                    'retention-preview', :key, :created)
        """), {"gid": gid, "key": key, "created": created})

    before = (await db_session.execute(text("""
        SELECT id, amount, meta, updated_at
          FROM efhc_core.efhc_transfers_log
         WHERE global_id=:gid ORDER BY id
    """), {"gid": gid})).all()
    assert len(before) == 3
    current_timeout = (await db_session.execute(text(
        "SHOW statement_timeout"
    ))).scalar_one()
    app = FastAPI()
    app.include_router(routes.router)
    url = "/admin/reports/retention-preview"

    async def db_override():
        yield db_session

    async def allow():
        return deps.VerifiedAdminPrincipal(
            global_id=88, admin_id=1, role="SuperAdmin",
            is_admin=True, auth_source="isolated-postgresql-test",
        )

    async def deny():
        raise HTTPException(status_code=403)

    app.dependency_overrides[routes.get_db] = db_override
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://isolated",
    ) as client:
        assert (await client.get(url)).status_code == 401
        app.dependency_overrides[routes.require_admin] = deny
        assert (await client.get(url)).status_code == 403
        app.dependency_overrides[routes.require_admin] = allow
        monkeypatch.setattr(storage, "_read_metric_bytes", lambda: None)
        response = await client.get(url)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        body = response.json()
        assert body["minimum_age_days"] == 370
        assert body["safe_eligible_count"] == "0"
        assert body["safe_eligible_bytes"] == "0"
        assert body["cleanup_available"] is False
        assert body["storage"]["postgresql_storage"] is None
        assert body["storage"]["database_storage_relation"] == "unknown"
        assert body["storage"]["database_capacity_bytes"] is None
        assert body["storage"]["database_level"] is None
        assert "render_application" not in body["storage"]
        assert len(body["tables"]) == 6
        assert {r["name"] for r in body["tables"]} == set(
            crud.TABLE_NAMES
        )
        ledger = next(
            r for r in body["tables"]
            if r["name"] == "efhc_transfers_log"
        )
        expected = (await db_session.execute(text("""
            SELECT count(*) FROM efhc_core.efhc_transfers_log
             WHERE created_at <= :cutoff
        """), {"cutoff": datetime.fromisoformat(
            body["cutoff_at"]
        )})).scalar_one()
        assert expected >= 2
        assert ledger["age_candidate_count"] == str(expected)
        assert ledger["age_count_state"] == "exact"
        assert int(ledger["total_bytes"]) == (
            int(ledger["table_bytes"]) + int(ledger["indexes_bytes"])
        )
        assert int(ledger["toast_bytes"]) <= int(ledger["table_bytes"])
        assert int(ledger["total_bytes"]) >= 0

        monkeypatch.setattr(crud, "AGE_COUNT_LIMIT", 1)
        bounded = (await client.get(url)).json()
        ledger = next(
            r for r in bounded["tables"]
            if r["name"] == "efhc_transfers_log"
        )
        assert ledger["age_candidate_count"] is None
        assert ledger["age_count_state"] == "bounded"
        assert bounded["safe_eligible_count"] == "0"

        async def unavailable(*args, **kwargs):
            from sqlalchemy.exc import SQLAlchemyError

            raise SQLAlchemyError("timeout")
        monkeypatch.setattr(crud, "read_age_counts", unavailable)
        unknown = (await client.get(url)).json()
        assert all(
            row["age_candidate_count"] is None
            and row["age_count_state"] == "unavailable"
            for row in unknown["tables"]
        )
        assert unknown["cleanup_available"] is False
        assert (await client.post(url, json={})).status_code == 405
    assert set(app.openapi()["paths"][url]) == {"get"}
    assert (await db_session.execute(text(
        "SHOW statement_timeout"
    ))).scalar_one() == current_timeout
    assert (await db_session.execute(text("""
        SELECT id, amount, meta, updated_at
          FROM efhc_core.efhc_transfers_log
         WHERE global_id=:gid ORDER BY id
    """), {"gid": gid})).all() == before
