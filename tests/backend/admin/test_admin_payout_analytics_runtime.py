from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import text

from app.routes import admin_reports_routes
from app.services.admin import admin_domain_report_service as service

pytestmark = pytest.mark.asyncio


async def test_payout_analytics_uses_confirmed_processed_time_and_exact_amounts(db_session):
    gid = 8000000097
    await db_session.execute(text("""
        INSERT INTO efhc_core.users
        (global_id, username, is_vip, is_active, main_balance, bonus_balance,
         total_generated_kwh, exchanged_kwh_total, created_at, updated_at)
        VALUES (:gid, 'payout-analytics-proof', false, true, 0, 0, 0, 0, now(), now())
    """), {"gid": gid})

    async def request(key, amount, status, created_hours, processed_hours, digest=None):
        return (await db_session.execute(text("""
            INSERT INTO efhc_core.withdraw_requests
            (global_id, amount, status, idempotency_key, hold_done, refund_done,
             tx_hash, created_at, updated_at, processed_at)
            VALUES (:gid, :amount, :status, :key, true, false, :digest,
                    now() - make_interval(hours => :created_hours), now(),
                    CASE WHEN CAST(:processed_hours AS integer) IS NULL THEN NULL
                         ELSE date_trunc('hour', now(), 'UTC')
                              - make_interval(hours => :processed_hours) END)
            RETURNING id
        """), {"gid": gid, "amount": Decimal(amount), "status": status, "key": key,
               "created_hours": created_hours, "processed_hours": processed_hours,
               "digest": digest})).scalar_one()

    async def audit(wid, action, details):
        await db_session.execute(text("""
            INSERT INTO efhc_admin.admin_action_log
            (action, target_type, target_id, details_json)
            VALUES (:action, 'withdrawal', :wid, CAST(:details AS jsonb))
        """), {"action": action, "wid": str(wid), "details": json.dumps(details)})

    async def confirmed(key, amount, created_hours, processed_hours, digest):
        wid = await request(key, amount, "PAID", created_hours, processed_hours, digest)
        marker = {"meta": {"source": "scheduler_network_reconciliation", "tx_hash": digest}}
        await audit(wid, "WITHDRAWAL_PAYOUT_NETWORK_RECONCILED", marker)
        return wid, marker

    recent, marker = await confirmed("exact-recent", "10.12345678", 120, 2, "ab" * 32)
    # Duplicate audit evidence must not multiply the payment.
    await audit(recent, "WITHDRAWAL_PAYOUT_NETWORK_RECONCILED", marker)
    await confirmed("exact-week", "3.00000001", 180, 48, "bc" * 32)
    await confirmed("exact-old", "99.00000001", 800, 744, "cd" * 32)
    await confirmed("exact-60days", "7.00000003", 1450, 1440, "45" * 32)
    await confirmed("exact-120days", "8.00000004", 2890, 2880, "56" * 32)
    await confirmed("exact-200days", "9.00000005", 4810, 4800, "67" * 32)
    legacy_hash = "de" * 32
    legacy = await request("exact-legacy", "2.00000002", "PAID", 96, 4, legacy_hash)
    await audit(legacy, "WITHDRAWAL_WALLET_SEND_CONFIRMED",
                {"details": "payout_ref=fixture; sender_wallet=fixture; tx_hash=" + legacy_hash})
    await request("manual", "100.00000000", "PAID", 1, 1, "ef" * 32)
    wrong = await request("wrong-proof", "50.00000000", "PAID", 1, 1, "12" * 32)
    await audit(wrong, "WITHDRAWAL_PAYOUT_NETWORK_RECONCILED",
                {"meta": {"source": "scheduler_network_reconciliation", "tx_hash": "34" * 32}})
    await request("pending-old", "20.00000001", "PENDING", 800, None)
    await request("pending-new", "1.00000009", "PENDING", 1, None)
    await request("canceled", "80.00000000", "CANCELED", 1, 1)

    daily = await service.read_withdrawals(db_session, range_hours=24, bucket="hour")
    weekly = await service.read_withdrawals(db_session, range_hours=168, bucket="day")
    assert daily.payout_analytics is not None and weekly.payout_analytics is not None
    assert daily.payout_analytics.paid_total_efhc == "12.12345680"
    assert weekly.payout_analytics.paid_total_efhc == "15.12345681"
    for data in (daily.payout_analytics, weekly.payout_analytics):
        assert data.pending_total_efhc == "21.00000010"
        assert sum(Decimal(p.amount_efhc) for p in data.confirmed_paid_dynamics) == Decimal(data.paid_total_efhc)
        buckets = [p.bucket for p in data.confirmed_paid_dynamics]
        assert buckets == sorted(set(buckets)) and all(s.endswith("Z") for s in buckets)
    assert daily.domain == "withdrawals"
    assert all(isinstance(value, float) for value in daily.snapshot.values())
    # Actual ASGI route, real isolated PostgreSQL query, no production mutation.
    app = FastAPI()
    app.include_router(admin_reports_routes.router)

    async def override_db():
        yield db_session

    async def override_admin():
        return SimpleNamespace(global_id=gid, is_admin=True)

    app.dependency_overrides[admin_reports_routes.get_db] = override_db
    app.dependency_overrides[admin_reports_routes.require_admin] = override_admin
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        for hours, expected in ((2160, "121.12345685"), (4320, "129.12345689")):
            response = await client.get(
                "/admin/reports/withdrawals",
                params={"range_hours": hours, "bucket": "day"},
            )
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["range_hours"] == hours and body["synthetic"] is False
            data = body["payout_analytics"]
            assert data["paid_total_efhc"] == expected
            assert data["pending_total_efhc"] == "21.00000010"
            points = data["confirmed_paid_dynamics"]
            assert sum(Decimal(point["amount_efhc"]) for point in points) == Decimal(expected)
            assert all(point["bucket"].endswith("T00:00:00Z") for point in points)
        for hours, bucket in ((4321, "day"), (721, "hour")):
            response = await client.get(
                "/admin/reports/withdrawals", params={"range_hours": hours, "bucket": bucket}
            )
            assert response.status_code == 422
    assert (await db_session.execute(text("SELECT count(*) FROM efhc_core.withdraw_requests"))).scalar_one() == 12
