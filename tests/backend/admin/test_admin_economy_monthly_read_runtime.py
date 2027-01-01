"""Monthly read views: immutable totals and disjoint live evidence."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import text

from app.routes import admin_reports_routes

pytestmark = pytest.mark.asyncio


async def test_sealed_month_read_and_all_history(db_session):
    db = db_session
    today = datetime.now(UTC)
    current = today.date().replace(day=1)
    previous = (current - timedelta(days=1)).replace(day=1)
    next_month = date(
        current.year + int(current.month == 12),
        1 if current.month == 12 else current.month + 1, 1,
    )
    await db.execute(text("""
        INSERT INTO efhc_core.economy_monthly_snapshot
          (month_start, period_end, tracking_started_at, state,
           computed_at, external_proof_coverage,
           gram_paid_d9, gram_legacy_paid_d8, usdt_paid_d6,
           efhc_paid_d8, gram_received_d8, usdt_received_d8,
           efhc_received_d8, receipts_total_efhc_d8,
           vip_gram_paid_d9, vip_gram_legacy_paid_d8,
           vip_usdt_paid_d6, vip_efhc_paid_d8,
           withdrawals_paid_d8, generation_credited_d8,
           bonus_awarded_d8, stock_as_of, stock_exact_at_boundary,
           stock_reserve_d8)
        VALUES (:previous, :current, now(), 'closed', now(),
                'expired_possible', 1000000001, 100000001, NULL,
                0, 100000000, 0, 0, 100000000,
                2000000001, 0, 3000000, 400000001,
                500000001, 700000001, 10000001,
                now(), false, 900000000)
    """), {"previous": previous, "current": current})
    await db.execute(text("""
        INSERT INTO efhc_core.economy_monthly_snapshot
          (month_start, period_end, tracking_started_at)
        VALUES (:current, :next_month, now())
    """), {"current": current, "next_month": next_month})
    gid = 8000000097
    await db.execute(text("""
        INSERT INTO efhc_core.users
          (global_id, username, is_vip, is_active, main_balance,
           bonus_balance, total_generated_kwh, exchanged_kwh_total,
           created_at, updated_at)
        VALUES (:gid, 'monthly-view', false, true, 0, 0, 0, 0,
                now(), now())
    """), {"gid": gid})
    for key, amount, day in [
        ("sealed", "999.00000000", previous),
        ("current", "2.00000000", current),
    ]:
        await db.execute(text("""
            INSERT INTO efhc_core.efhc_transfers_log
              (global_id, amount, direction, balance_type, reason,
               idempotency_key, created_at)
            VALUES (:gid, CAST(:amount AS numeric), 'credit', 'main',
              'exchange_kwh_to_efhc', :key,
              CAST(:day AS date)::timestamp AT TIME ZONE 'UTC')
        """), {"gid": gid, "amount": amount, "key": key, "day": day})
    app = FastAPI()
    app.include_router(admin_reports_routes.router)

    async def override_db():
        yield db

    async def allow():
        return SimpleNamespace(global_id=gid, is_admin=True)

    async def deny():
        raise HTTPException(status_code=403)

    app.dependency_overrides[admin_reports_routes.get_db] = override_db
    app.dependency_overrides[admin_reports_routes.require_admin] = allow
    before = (await db.execute(text(
        "SELECT count(*) FROM efhc_core.economy_monthly_snapshot"
    ))).scalar_one()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/admin/reports/economy/monthly")
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["months"]) == 1
        month = body["months"][0]
        assert month["month_start"] == previous.isoformat()
        assert month["external_proof_coverage"] == "expired_possible"
        assert month["gram_paid"] == "1.000000001"
        assert month["usdt_paid"] is None
        assert month["stock_reserve"] is None
        assert month["generation_credited"] == "7.00000001"

        assert month["vip_efhc_paid"] == "4.00000001"
        assert "year_report" not in body
        if 2026 <= previous.year <= 2029:
            selected = await client.get(
                "/admin/reports/economy/monthly",
                params={"year": previous.year},
            )
            assert selected.status_code == 200, selected.text
            annual = selected.json()["year_report"]
            assert annual["year"] == previous.year
            assert annual["period_start"] == f"{previous.year}-01-01"
            assert len(annual["periods"]) + len(
                annual["missing_months"]
            ) == annual["expected_months"]
            closed = next(
                item for item in annual["periods"]
                if item["month_start"] == previous.isoformat()
            )
            assert closed["state"] == "closed"
            assert closed["values"]["generation_credited"] == (
                "7.00000001"
            )
            assert closed["values"]["stock_reserve"] is None
            assert annual["values"]["stock_reserve"] is None
            ambiguous = await client.get(
                "/admin/reports/economy/monthly",
                params={
                    "year": previous.year, "before": previous.isoformat(),
                },
            )
            assert ambiguous.status_code == 422
        lifetime = await client.get("/admin/reports/economy?period=all")
        assert lifetime.status_code == 200, lifetime.text
        data = lifetime.json()
        assert data["generation"]["credited_efhc"] == "9.00000001"
        assert data["receipts"][0]["paid"] == "1.000000001"
        assert data["receipts"][1]["paid"] is None
        assert data["history_archived_through"] is not None
        assert data["history_scope"] == "retained_verified"
        older = await client.get(
            "/admin/reports/economy/monthly",
            params={"before": previous.isoformat()},
        )
        assert older.json()["months"] == []
        app.dependency_overrides[
            admin_reports_routes.require_admin
        ] = deny
        assert (await client.get(
            "/admin/reports/economy/monthly"
        )).status_code == 403
        assert (await client.get(
            "/admin/reports/economy/monthly", params={"year": 2026},
        )).status_code == 403
    assert (await db.execute(text(
        "SELECT count(*) FROM efhc_core.economy_monthly_snapshot"
    ))).scalar_one() == before
