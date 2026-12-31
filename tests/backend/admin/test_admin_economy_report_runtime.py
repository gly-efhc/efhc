"""Economic dashboard: real isolated PostgreSQL proof and ASGI route."""
from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from sqlalchemy import text

from app.routes import admin_reports_routes

pytestmark = pytest.mark.asyncio


async def test_economic_report_exact_proof_period_and_read_only(db_session):
    db = db_session
    gid = 8000000096
    await db.execute(text("""
        INSERT INTO efhc_core.users
        (global_id, username, is_vip, is_active, main_balance, bonus_balance,
         total_generated_kwh, exchanged_kwh_total, created_at, updated_at)
        VALUES (:gid, 'economy-proof', false, true, 0, 0, 0, 0, now(), now())
    """), {"gid": gid})

    async def ledger(key, reason, amount, *, kind="main", direction="credit",
                     mirror=False, hours=1, meta=None):
        await db.execute(text("""
            INSERT INTO efhc_core.efhc_transfers_log
              (global_id, system_entity, amount, direction, balance_type,
               reason, idempotency_key, meta, created_at)
            VALUES (:gid, :entity, :amount, :direction, :kind,
                    :reason, :key, :meta,
                    now() - make_interval(hours => :hours))
        """), {
            "gid": None if mirror else gid,
            "entity": "BANK_EFHC" if mirror else None,
            "amount": Decimal(amount), "direction": direction, "kind": kind,
            "reason": reason, "key": key, "meta": json.dumps(meta or {}),
            "hours": hours,
        })

    async def external(iid, asset, atomic, amount, quantity, *, purpose,
                       order_id=None, type_="EFHC", hours=1, legacy=False,
                       credit=True):
        digest = f"{iid:064x}"
        prefix = "EFHC" if legacy else "EFHC2"
        payload = f"{prefix}:{purpose}:{iid}:G{gid}"
        if not legacy:
            payload += f":{asset}:{atomic}"
        await db.execute(text("""
            INSERT INTO efhc_core.payment_intents
              (id, global_id, purpose, asset, amount_asset_d8, efhc_amount_d8,
               status, idempotency_key, payload, to_address, external_tx_hash,
               created_at, expires_at, updated_at)
            VALUES (:iid, :gid, :purpose, :asset, :amount, :quantity,
                    'CONFIRMED', :key, :payload, 'fixture', :digest,
                    now() - make_interval(hours => :hours),
                    now(), now() - make_interval(hours => :hours))
        """), {
            "iid": iid, "gid": gid, "purpose": purpose, "asset": asset,
            "amount": Decimal(amount), "quantity": Decimal(quantity),
            "key": f"econ-intent-{iid}", "payload": payload,
            "digest": digest, "hours": hours,
        })
        await db.execute(text("""
            INSERT INTO efhc_core.tx_hash_locks
              (tx_hash, purpose, intent_id, order_id, global_id,
               trusted_operation_at, server_first_seen_at, created_at)
            VALUES (:digest, :purpose, :iid, :oid, :gid,
                    now() - make_interval(hours => :hours),
                    now(), now())
        """), {"digest": digest, "purpose": purpose, "iid": iid,
               "oid": order_id, "gid": gid, "hours": hours})
        if order_id is not None:
            await db.execute(text("""
                INSERT INTO efhc_core.shop_orders
                  (id, global_id, type, status, quantity_efhc, expected_amount,
                   tx_hash, extra, paid_at)
                VALUES (:oid, :gid, :type, :status, :quantity, :amount,
                        :digest, CAST(:extra AS jsonb),
                        now() - make_interval(hours => :hours))
            """), {"oid": order_id, "gid": gid, "type": type_,
                   "status": "PAID_AUTO" if type_ == "EFHC" else "PAID_PENDING_MANUAL",
                   "quantity": Decimal(quantity), "amount": Decimal(amount),
                   "digest": digest, "extra": json.dumps({
                       "intent_id": iid, "payment_method": asset,
                   }), "hours": hours})
        if credit:
            key = (f"intent:{iid}:shop_credit" if order_id is not None
                   else f"intent:{iid}:confirm:{digest}")
            reason = ("shop_external_efhc_confirm" if order_id is not None
                      else "deposit_efhc_confirm")
            await ledger(key, reason, quantity, hours=hours)

    await external(810001, "TON", 1234567891, "1.23456789", "10.12345678",
                   purpose="shop_external", order_id=810001)
    await external(810002, "USDT", 2345678, "2.34567800", "20.00000009",
                   purpose="deposit_efhc")
    await external(810003, "TON", 0, "3.12345678", "30.00000001",
                   purpose="deposit_efhc", legacy=True, hours=48)
    await external(810004, "TON", 1123456789, "1.12345678", "0",
                   purpose="shop_external", order_id=810004, type_="NFT",
                   credit=False)
    await external(810005, "USDT", 999999, "0.99999900", "99",
                   purpose="shop_external", order_id=810005, credit=False)

    # Legacy D8 USDT with nonrepresentable transport units must not round;
    # its separately proven exact EFHC credit still contributes to all-time.
    await external(810007, "USDT", 0, "0.12345678", "1.00000001",
                   purpose="deposit_efhc", legacy=True, hours=48)

    # Direct EFHC deposit is unique and must match the actual owner credit.
    digest = "ab" * 32
    await db.execute(text("""
        INSERT INTO efhc_core.tx_hash_locks
          (tx_hash, purpose, global_id, trusted_operation_at,
           server_first_seen_at, created_at)
        VALUES (:digest, 'watcher_efhc_jetton_nomemo', :gid, now(), now(), now())
    """), {"digest": digest, "gid": gid})
    await db.execute(text("""
        INSERT INTO efhc_core.ton_inbox_logs
          (tx_hash, resolved_global_id, amount, status, meta, processed_at)
        VALUES (:digest, :gid, 4.00000001, 'credited', CAST(:meta AS jsonb), now())
    """), {"digest": digest, "gid": gid, "meta": json.dumps({
        "transport_version": 2, "asset": "JETTON", "financial_asset": "EFHC",
        "token_decimals": 8, "amount_atomic": "400000001",
        "credited_efhc": "4.00000001",
        "deposit_purpose": "direct_efhc_jetton_deposit",
    })})
    await ledger(f"jetton:efhc:nomemo:{digest}", "efhc_jetton_nomemo_wallet_bound",
                 "4.00000001")
    await db.execute(text("""
        INSERT INTO efhc_core.shop_orders
          (id, global_id, type, status, expected_amount, idempotency_key, extra, paid_at)
        VALUES (810006, :gid, 'NFT', 'PAID_PENDING_MANUAL', 8.00000001,
                'econ-vip', CAST(:extra AS jsonb), now())
    """), {"gid": gid, "extra": json.dumps({
        "payment_method": "EFHC", "sku": "VIP_FIXTURE", "request_quantity": 1,
    })})
    await ledger("econ-vip:bonus", "shop:VIP_FIXTURE", "2", kind="bonus",
                 direction="debit", meta={"item_code": "VIP_FIXTURE", "qty": 1})
    await ledger("econ-vip:main", "shop:VIP_FIXTURE", "6.00000001",
                 direction="debit", meta={"item_code": "VIP_FIXTURE", "qty": 1})

    await ledger("econ-exchange", "exchange_kwh_to_efhc", "8.00000001")
    await ledger("econ-panel-exchange", "panel_spend_kwh_conversion", "0.12345678")
    await ledger("econ-old-exchange", "exchange_kwh_to_efhc", "1", hours=800)
    await ledger("econ-mirror", "exchange_kwh_to_efhc", "100", mirror=True)
    await ledger("econ-bonus", "referral_active_unit", "0.10000000", kind="bonus")
    await ledger("econ-not-bonus", "referral_active_unit", "9", kind="main")
    await ledger("econ-unrelated", "other", "5", kind="bonus")

    async def withdrawal(key, status, amount, proof=False):
        wid = (await db.execute(text("""
            INSERT INTO efhc_core.withdraw_requests
              (global_id, amount, status, idempotency_key, hold_done, refund_done,
               tx_hash, processed_at)
            VALUES (:gid, :amount, CAST(:status AS varchar), :key, true, false,
                    :digest, CASE WHEN CAST(:status AS varchar) = 'PAID'
                                  THEN now() ELSE NULL END)
            RETURNING id
        """), {"gid": gid, "amount": Decimal(amount), "status": status,
               "key": key, "digest": key if status == "PAID" else None})).scalar_one()
        if status == "PENDING" and proof:
            await ledger(f"{key}:hold", "withdraw_hold", amount,
                         direction="debit", meta={"withdraw_request_id": wid})
        elif proof:
            marker = json.dumps({"meta": {
                "source": "scheduler_network_reconciliation", "tx_hash": key,
            }})
            for _ in range(2):
                await db.execute(text("""
                    INSERT INTO efhc_admin.admin_action_log
                      (action,target_type,target_id,details_json)
                    VALUES ('WITHDRAWAL_PAYOUT_NETWORK_RECONCILED',
                            'withdrawal', :wid, CAST(:marker AS jsonb))
                """), {"wid": str(wid), "marker": marker})

    await withdrawal("econ-paid", "PAID", "11.00000001", True)
    await withdrawal("econ-no-proof", "PAID", "100")
    await withdrawal("econ-held", "PENDING", "12.00000002", True)
    await withdrawal("econ-no-hold", "PENDING", "99")

    await ledger("econ-bank-credit", "economy-fixture", "4.12345678",
                 mirror=True)
    await ledger("econ-bank-debit", "economy-fixture", "3.00000001",
                 direction="debit", mirror=True)
    await ledger("econ-bank-old", "economy-fixture", "2", mirror=True,
                 hours=48)

    await db.execute(text("""
        INSERT INTO efhc_core.bank_metrics_snapshot
          (id, reserve_efhc_d8, circulation_efhc_d8, users_main_efhc_d8,
           users_bonus_efhc_d8, generated_kwh_d8, pending_kwh_d8, updated_at)
        VALUES (1, -100000001, 200000001, 190000001, 10000000,
                300000001, 400000001, now())
        ON CONFLICT (id) DO UPDATE SET
          reserve_efhc_d8=excluded.reserve_efhc_d8,
          circulation_efhc_d8=excluded.circulation_efhc_d8,
          users_main_efhc_d8=excluded.users_main_efhc_d8,
          users_bonus_efhc_d8=excluded.users_bonus_efhc_d8,
          generated_kwh_d8=excluded.generated_kwh_d8,
          pending_kwh_d8=excluded.pending_kwh_d8, updated_at=excluded.updated_at
    """))

    bank_expected = (await db.execute(text("""
        SELECT
          (SELECT balance FROM efhc_core.bank_balance
            WHERE key='EFHC_MAIN') AS closing,
          coalesce(sum(amount) FILTER (WHERE direction='credit'),0)
            AS credit,
          coalesce(sum(amount) FILTER (WHERE direction='debit'),0)
            AS debit
        FROM efhc_core.efhc_transfers_log
        WHERE system_entity='BANK_EFHC' AND global_id IS NULL
          AND created_at >= now() - interval '24 hours'
    """))).mappings().one()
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
    ledger_count = (await db.execute(text(
        "SELECT count(*) FROM efhc_core.efhc_transfers_log"
    ))).scalar_one()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        daily = await client.get("/admin/reports/economy?period=24h")
        assert daily.status_code == 200, daily.text
        body = daily.json()
        assert body["period"] == "24h" and body["period_start"] is not None
        assert body["history_scope"] == "retained_verified"
        rows = {row["currency"]: row for row in body["receipts"]}
        assert rows["GRAM"]["paid"] == "1.234567891"
        assert rows["GRAM"]["legacy_gram_paid_d8"] == "0.00000000"
        assert rows["USDT"]["paid"] == "2.345678"
        assert rows["EFHC"]["paid"] == rows["EFHC"]["efhc_received"] == "4.00000001"
        assert body["receipts_total_efhc_received"] == "34.12345688"
        vip = {row["currency"]: row["paid"] for row in body["vip_income"]}
        assert vip == {"GRAM": "1.123456789", "USDT": "0.000000", "EFHC": "8.00000001"}
        assert body["withdrawals"] == {
            "paid_efhc": "11.00000001", "pending_held_efhc": "12.00000002",
        }
        assert body["generation"]["credited_efhc"] == "8.12345679"
        assert body["bonuses"]["awarded_efhcb"] == "0.10000000"
        assert body["bonuses"]["outstanding_efhcb"] == "0.10000000"
        assert body["snapshot"]["bank_reserve_efhc"] == "-1.00000001"
        assert "new_obligations_efhcm" in body["snapshot"]
        assert "fixed_obligations_efhcm" in body["snapshot"]
        assert "panel_spent_efhc" in body["snapshot"]
        statement = body["bank_statement"]
        assert Decimal(statement["credit_efhc"]) == bank_expected["credit"]
        assert Decimal(statement["debit_efhc"]) == bank_expected["debit"]
        if bank_expected["closing"] is not None:
            assert Decimal(statement["closing_efhc"]) == bank_expected["closing"]
            assert (Decimal(statement["opening_efhc"])
                    + Decimal(statement["credit_efhc"])
                    - Decimal(statement["debit_efhc"])
                    == Decimal(statement["closing_efhc"]))
        else:
            assert statement["opening_efhc"] is None
            assert statement["closing_efhc"] is None
        assert body["generation"]["generated_kwh_total"] == "3.00000001"
        assert body["generation"]["pending_kwh"] == "4.00000001"
        lifetime = await client.get("/admin/reports/economy?period=all")
        assert lifetime.status_code == 200, lifetime.text
        body = lifetime.json()
        assert body["period_start"] is None
        assert body["receipts"][0]["legacy_gram_paid_d8"] == "3.12345678"
        assert body["receipts"][1]["paid"] is None
        assert body["receipts"][1]["efhc_received"] == "21.00000010"
        assert body["receipts_total_efhc_received"] == "65.12345690"
        assert body["generation"]["credited_efhc"] == "9.12345679"
        assert (await client.get("/admin/reports/economy?period=year")).status_code == 422
        app.dependency_overrides[admin_reports_routes.require_admin] = deny
        assert (await client.get("/admin/reports/economy")).status_code == 403
    assert (await db.execute(text(
        "SELECT count(*) FROM efhc_core.efhc_transfers_log"
    ))).scalar_one() == ledger_count
