from __future__ import annotations

# ruff: noqa: E402,I001

from types import SimpleNamespace

import pytest
from fastapi import FastAPI

httpx = pytest.importorskip("httpx")
sqlalchemy = pytest.importorskip("sqlalchemy")
text = sqlalchemy.text

from app.routes import admin_withdrawals_routes  # noqa: E402

pytestmark = pytest.mark.asyncio


async def _insert_user(db, *, global_id: int) -> None:
    await db.execute(
        text(
            """
            INSERT INTO efhc_core.users (
                global_id, username, is_vip, is_active,
                main_balance, bonus_balance,
                total_generated_kwh, exchanged_kwh_total,
                created_at, updated_at
            ) VALUES (
                :global_id, :username, false, true,
                '100.00000000', '0.00000000',
                '0.00000000', '0.00000000',
                NOW(), NOW()
            )
            """
        ),
        {
            "global_id": global_id,
            "username": f"user_{global_id}",
        },
    )
    await db.commit()


async def _insert_withdraw(db, *, global_id: int) -> int:
    result = await db.execute(
        text(
            """
            INSERT INTO efhc_core.withdraw_requests (
                global_id, amount, status, idempotency_key,
                hold_done, refund_done, external_address,
                created_at, updated_at
            ) VALUES (
                :global_id, '4.00000000', 'PENDING', :idk,
                false, false, :external_address,
                NOW(), NOW()
            )
            RETURNING id
            """
        ),
        {
            "global_id": global_id,
            "idk": f"wd-route-list-{global_id}",
            "external_address": (
                "UQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAJKZ"
            ),
        },
    )
    await db.commit()
    return int(result.scalar_one())


def _app(db_session, *, admin: bool) -> FastAPI:
    app = FastAPI()
    app.include_router(admin_withdrawals_routes.router)

    async def override_get_db():
        yield db_session

    app.dependency_overrides[
        admin_withdrawals_routes.get_db
    ] = override_get_db
    if admin:
        async def override_admin():
            return SimpleNamespace(
                global_id=5_900_000_001,
                admin_id=1,
                role="SuperAdmin",
                is_admin=True,
            )

        app.dependency_overrides[
            admin_withdrawals_routes.require_admin
        ] = override_admin
    return app


async def test_get_admin_withdrawals_returns_real_rows(db_session):
    global_id = 5_232_010_001
    await _insert_user(
        db_session, global_id=global_id
    )
    wid = await _insert_withdraw(
        db_session, global_id=global_id
    )
    app = _app(db_session, admin=True)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:
        response = await client.get("/admin/withdrawals")

    assert response.status_code == 200
    payload = response.json()
    assert isinstance(payload, list)
    expected_id = str(wid)
    assert any(row["id"] == expected_id for row in payload)
    row = next(row for row in payload if row["id"] == expected_id)
    assert row["global_id"] == f"{global_id:010d}"
    assert row["status"] == "PENDING"


async def test_get_admin_withdrawals_requires_admin(db_session):
    app = _app(db_session, admin=False)
    transport = httpx.ASGITransport(app=app)

    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:
        response = await client.get("/admin/withdrawals")

    assert response.status_code in {401, 403}


async def test_payout_evidence_reuses_exact_server_reservation_digest(db_session, monkeypatch):
    import hashlib

    app = _app(db_session, admin=True)
    async def admin_write():
        return SimpleNamespace(global_id=88, admin_id=1, role="SuperAdmin", is_admin=True)
    app.dependency_overrides[admin_withdrawals_routes.require_admin_write] = admin_write
    received = []

    async def reserve(db, *, request_id, admin, payload, idempotency_key):
        received.append(idempotency_key)
        return {"ok": True, "result": {"idempotency_key": idempotency_key}}

    async def evidence(db, *, request_id, admin, payload, idempotency_key):
        received.append(idempotency_key)
        assert idempotency_key == received[0]
        return {"ok": True, "result": {"evidence_only": True}}

    monkeypatch.setattr(admin_withdrawals_routes.withdraw_operations, "admin_payout_reserve_operation", reserve)
    monkeypatch.setattr(admin_withdrawals_routes.withdraw_operations, "admin_payout_evidence_operation", evidence)
    transport = httpx.ASGITransport(app=app)
    raw = "admin-withdraw-reserve-fixture-unique"
    expected = hashlib.sha256(raw.encode()).hexdigest()
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        first = await client.post("/admin/withdrawals/432/payout-reserve",
            headers={"Idempotency-Key": raw}, json={"sender_wallet_address": "0:" + "a" * 64})
        assert first.status_code == 200
        key = first.json()["result"]["idempotency_key"]
        assert key == expected
        correct = await client.post("/admin/withdrawals/432/payout-evidence",
            headers={"Idempotency-Key": key}, json={"wallet_send_confirmed": True})
        assert correct.status_code == 200
        bad = await client.post("/admin/withdrawals/432/payout-evidence",
            headers={"Idempotency-Key": raw}, json={"wallet_send_confirmed": True})
        assert bad.status_code == 400
    assert received == [expected, expected]
