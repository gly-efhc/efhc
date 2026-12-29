from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from app.crud.admin.admin_bank_crud import read_rollback_transfer
from app.crud.bank_metrics_snapshot_crud import read_snapshot_source
from app.deps import VerifiedAdminPrincipal, get_db, require_admin
from app.routes.admin_panels_routes import router as admin_panels_router
from app.services.admin import admin_panel_protective_service as protective
from app.services.admin.admin_bank_service import BankService
from app.services.admin.admin_rbac import EFHC_SUPERADMIN_GLOBAL_ID, AdminRole, AdminUser
from app.services.panels_service import activate_panel
from app.services.transactions_service import credit_user_from_bank
from app.services.withdraw_service import (
    cancel_withdraw,
    request_withdraw,
)
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = pytest.mark.integration


async def _seed_control_bank_and_owner(
    db: AsyncSession,
    *,
    tg_id: int | None,
    main_balance: str = "0",
    bonus_balance: str = "0",
) -> int:
    global_id = int(
        (
            await db.execute(
                text(
                    "INSERT INTO efhc_core.users "
                    "(main_balance, bonus_balance) "
                    "VALUES (:main_balance, :bonus_balance) "
                    "RETURNING global_id"
                ),
                {
                    "main_balance": main_balance,
                    "bonus_balance": bonus_balance,
                },
            )
        ).scalar_one()
    )
    if tg_id is not None:
        await db.execute(
            text(
                "INSERT INTO efhc_core.user_identities ("
                "global_id, provider, provider_tenant, provider_subject, "
                "status, is_primary, is_verified, verified_at"
                ") VALUES ("
                ":global_id, 'telegram', 'default', :subject, "
                "'active', true, true, now()"
                ")"
            ),
            {"global_id": global_id, "subject": str(int(tg_id))},
        )
    return global_id



@pytest.mark.asyncio
async def test_canonical_global_owner_и_idempotency_ledger(
    db_session: AsyncSession,
) -> None:
    telegram_global_id = await _seed_control_bank_and_owner(
        db_session, tg_id=916410001
    )
    await db_session.commit()

    first = await credit_user_from_bank(
        db_session,
        global_id=telegram_global_id,
        amount=Decimal("5"),
        reason="owner-selector",
        idempotency_key="owner-selector-equivalence",
    )
    second = await credit_user_from_bank(
        db_session,
        global_id=telegram_global_id,
        amount=Decimal("5"),
        reason="owner-selector",
        idempotency_key="owner-selector-equivalence",
    )
    assert first.global_id == telegram_global_id
    assert second.detail == "idempotent"
    assert second.global_id == telegram_global_id
    count = int(
        (
            await db_session.execute(
                text(
                    "SELECT count(*) FROM efhc_core.efhc_transfers_log "
                    "WHERE idempotency_key = "
                    "'owner-selector-equivalence'"
                )
            )
        ).scalar_one()
    )
    assert count == 1


@pytest.mark.asyncio
async def test_ton_only_credit_panel_withdraw_и_cancel(
    db_session: AsyncSession,
) -> None:
    global_id = await _seed_control_bank_and_owner(
        db_session,
        tg_id=None,
        main_balance="250",
    )
    await db_session.commit()

    credit = await credit_user_from_bank(
        db_session,
        global_id=global_id,
        amount=Decimal("10"),
        reason="ton-only-owner",
        idempotency_key="ton-only-owner-credit",
    )
    assert credit.tg_id is None
    assert credit.global_id == global_id
    transfer_owner = (
        await db_session.execute(
            text(
                "SELECT tg_id, global_id "
                "FROM efhc_core.efhc_transfers_log "
                "WHERE idempotency_key = 'ton-only-owner-credit'"
            )
        )
    ).first()
    assert transfer_owner is not None
    assert transfer_owner[0] is None
    assert int(transfer_owner[1]) == global_id

    purchase = await activate_panel(
        db_session,
        global_id=global_id,
        qty=1,
        idempotency_key="ton-only-owner-panel",
    )
    assert purchase.created_panel_ids
    panel_owner = (
        await db_session.execute(
            text(
                "SELECT global_id FROM efhc_core.panels "
                "WHERE id = :panel_id"
            ),
            {"panel_id": purchase.created_panel_ids[0]},
        )
    ).first()
    assert panel_owner is not None
    assert int(panel_owner[0]) == global_id

    request = await request_withdraw(
        db_session,
        global_id=global_id,
        amount=Decimal("10"),
        idempotency_key="ton-only-owner-withdraw",
        external_address="EQ_TEST_WITHDRAW_DESTINATION",
    )
    assert request.global_id == global_id
    assert request.tg_id is None
    canceled = await cancel_withdraw(
        db_session,
        global_id=global_id,
        request_id=request.id,
    )
    assert canceled.status == "CANCELED"
    assert canceled.refund_done is True


@pytest.mark.asyncio
async def test_panel_lifecycle_energy_settlement_and_replay(db_session, monkeypatch):
    gid = await _seed_control_bank_and_owner(db_session, tg_id=None)
    admin = AdminUser(id=1, global_id=EFHC_SUPERADMIN_GLOBAL_ID, role=AdminRole.SUPERADMIN)
    await db_session.execute(text(
        "INSERT INTO efhc_core.users (global_id) VALUES (:actor) ON CONFLICT DO NOTHING"
    ), {"actor": admin.global_id})
    app = FastAPI()
    app.include_router(admin_panels_router)

    async def test_admin():
        return VerifiedAdminPrincipal(
            global_id=admin.global_id,
            admin_id=admin.id,
            role=admin.role,
            is_admin=True,
            auth_source="fixture",
        )

    async def test_db():
        return db_session

    app.dependency_overrides[get_db] = test_db
    app.dependency_overrides[require_admin] = test_admin
    delivered = AsyncMock()
    monkeypatch.setattr(protective.AdminNotifier, "notify_generic", AsyncMock(return_value=1))
    monkeypatch.setattr(protective.AdminNotifier, "send_telegram_after_commit", delivered)

    async def fund(total):
        await db_session.execute(text(
            "UPDATE efhc_core.users SET main_balance=30, bonus_balance=50, "
            "total_generated_kwh=:total WHERE global_id=:gid"
        ), {"gid": gid, "total": total})
        await db_session.commit()

    async def assert_settlement(key, reason, total, exchanged):
        rows = (await db_session.execute(text(
            "SELECT idempotency_key, global_id, system_entity, direction, "
            "balance_type, amount, reason FROM efhc_core.efhc_transfers_log "
            "WHERE starts_with(idempotency_key, :prefix) "
            "OR starts_with(idempotency_key, :mirror_prefix)"
        ), {"prefix": key + ":", "mirror_prefix": "mirror:" + key + ":"})).all()
        keyed = {row.idempotency_key: row[1:] for row in rows}
        expected = {
            "bonus": ("debit", "bonus", 50, reason),
            "main": ("debit", "main", 30, reason),
            "energy": ("credit", "main", 20, "panel_spend_kwh_conversion"),
            "converted:main": ("debit", "main", 20, reason),
        }
        assert len(keyed) == 2 * len(expected)
        for part, (direction, balance, amount, entry_reason) in expected.items():
            assert keyed[f"{key}:{part}"] == (gid, None, direction, balance, amount, entry_reason)
            assert keyed[f"mirror:{key}:{part}"] == (
                None, "BANK_EFHC", "credit" if direction == "debit" else "debit",
                "main", amount, "mirror:" + entry_reason,
            )
        state = (await db_session.execute(text(
            "SELECT bonus_balance, main_balance, total_generated_kwh, exchanged_kwh_total "
            "FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).one()
        assert state == (0, 0, total, exchanged)

    await fund(40)
    key = "fixture-panel-forward"
    purchase = await activate_panel(
        db_session, global_id=gid, qty=1, idempotency_key=key,
        admin_actor_global_id=admin.global_id, admin_reason="Контрольное создание",
    )
    panel_id, = purchase.created_panel_ids
    assert (purchase.total_spent_bonus, purchase.total_spent_main) == (50, 50)
    replay = await activate_panel(
        db_session, global_id=gid, qty=1, idempotency_key=key,
        admin_actor_global_id=admin.global_id, admin_reason="Контрольное создание",
    )
    assert replay.created_panel_ids == [panel_id]
    await assert_settlement(key, "panel_activation", 40, 20)

    now = datetime.now(UTC)
    monkeypatch.setattr(protective, "utcnow", lambda: now)
    public_id = (await db_session.execute(text(
        "UPDATE efhc_core.panels SET generated_kwh=8, last_generated_at=:now "
        "WHERE id=:panel_id RETURNING public_id"
    ), {"panel_id": panel_id, "now": now})).scalar_one()
    await fund(40)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        endpoint = f"/admin/panels/{panel_id}/deactivate"
        headers = {"Idempotency-Key": "fixture-off"}
        assert (await client.patch(endpoint, headers=headers, json={"reason": "  "})).status_code == 422
        assert (await client.get("/admin/panels/", params={"dead_only": True})).status_code == 400
        capability = (await client.get(f"/admin/panels/{panel_id}")).json()
        assert capability["protective_lifecycle_allowed"] is True
        reason = {"reason": "  Контрольное отключение  "}
        assert (await client.patch(endpoint, headers=headers, json=reason)).status_code == 204
        assert (await client.patch(endpoint, headers=headers, json=reason)).status_code == 204
        owner = {"global_id": f"{gid:010d}"}
        assert (await client.get("/admin/panels/", params=owner)).json()["items"] == []
        dead = (await client.get("/admin/panels/", params={**owner, "dead_only": True})).json()["items"]
        assert [row["public_id"] for row in dead] == [public_id]
        assert dead[0]["lifecycle_reason_supported"] is True
        assert dead[0]["protective_lifecycle_allowed"] is True
    assert (await db_session.execute(text(
        "SELECT is_active, generated_kwh FROM efhc_core.panels WHERE id=:panel_id"
    ), {"panel_id": panel_id})).one() == (False, 0)
    await assert_settlement("fixture-off:reversal", "panel_protective_reversal", 32, 32)

    await fund(52)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        endpoint = f"/admin/panels/{panel_id}/activate"
        headers = {"Idempotency-Key": "fixture-on"}
        reason = {"reason": "Контрольное восстановление"}
        assert (await client.patch(endpoint, headers=headers, json=reason)).status_code == 204
        assert (await client.patch(endpoint, headers=headers, json=reason)).status_code == 204
        assert (await client.get("/admin/panels/", params={**owner, "dead_only": True})).json()["items"] == []
        capability = (await client.get(f"/admin/panels/{panel_id}")).json()
        assert capability["protective_lifecycle_allowed"] is True
    await assert_settlement("fixture-on:reactivation", "panel_reactivation", 52, 52)
    panel = (await db_session.execute(text(
        "SELECT id, public_id, is_active FROM efhc_core.panels WHERE global_id=:gid"
    ), {"gid": gid})).one()
    assert panel == (panel_id, public_id, True)
    assert (await read_snapshot_source(db_session))["panel_spent_efhc_d8"] == 30_000_000_000
    audit = (await db_session.execute(text(
        "SELECT action, actor_global_id, details_json->'meta'->>'admin_reason' "
        "FROM efhc_admin.admin_action_log WHERE target_type='panel' AND target_id=:id "
        "AND action IN ('PANEL_PROTECTIVE_DEACTIVATE', 'PANEL_DEAD_REACTIVATED') ORDER BY id"
    ), {"id": str(panel_id)})).all()
    assert audit == [
        ("PANEL_PROTECTIVE_DEACTIVATE", admin.global_id, "Контрольное отключение"),
        ("PANEL_DEAD_REACTIVATED", admin.global_id, "Контрольное восстановление"),
    ]
    assert delivered.await_count == 2


@pytest.mark.asyncio
async def test_user_panel_admin_lifecycle_cannot_be_bypassed(db_session):
    gid = await _seed_control_bank_and_owner(db_session, tg_id=None)
    admin = AdminUser(id=1, global_id=EFHC_SUPERADMIN_GLOBAL_ID, role=AdminRole.SUPERADMIN)
    await db_session.execute(text(
        "UPDATE efhc_core.users SET main_balance=200 WHERE global_id=:gid"
    ), {"gid": gid})
    await db_session.commit()
    purchase = await activate_panel(
        db_session, global_id=gid, qty=1, idempotency_key="fixture-user-origin",
    )
    panel_id, = purchase.created_panel_ids
    app = FastAPI()
    app.include_router(admin_panels_router)

    async def test_admin():
        return VerifiedAdminPrincipal(
            global_id=admin.global_id, admin_id=admin.id, role=admin.role,
            is_admin=True, auth_source="fixture",
        )

    async def test_db():
        return db_session

    app.dependency_overrides[get_db] = test_db
    app.dependency_overrides[require_admin] = test_admin
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        item = (await client.get(f"/admin/panels/{panel_id}")).json()
        assert item["protective_lifecycle_allowed"] is False
        for action in ("deactivate", "activate"):
            response = await client.patch(
                f"/admin/panels/{panel_id}/{action}",
                headers={"Idempotency-Key": f"fixture-forbidden-{action}"},
                json={"reason": "Не должно изменить баланс"},
            )
            assert response.status_code == 403
        item = (await client.get(f"/admin/panels/{panel_id}")).json()
        assert item["is_active"] is True
    assert (await db_session.execute(text(
        "SELECT count(*) FROM efhc_core.efhc_transfers_log "
        "WHERE starts_with(idempotency_key, 'fixture-forbidden-')"
    ))).scalar_one() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("operation,balance_type,direction", [
    ("credit_user_from_bank", "main", "credit"),
    ("credit_user_bonus_from_bank", "bonus", "credit"),
    ("debit_user_to_bank", "main", "debit"),
    ("debit_user_bonus_to_bank", "bonus", "debit"),
    ("exchange_kwh_to_efhc", "main", "credit"),
])
@pytest.mark.parametrize("failure", ["exception", "cancelled"])
async def test_bank_mirror_failure_rolls_back_both_balances_and_user_log(
    db_session, monkeypatch, operation, balance_type, direction, failure,
):
    import asyncio
    from app.services import transactions_service as tx

    gid = await _seed_control_bank_and_owner(
        db_session, tg_id=None, main_balance="30", bonus_balance="30"
    )
    # db_clean truncates bank_balance; seed a synthetic baseline explicitly.
    await db_session.execute(text(
        "INSERT INTO efhc_core.bank_balance(key,balance) "
        "VALUES ('EFHC_MAIN',1000)"
    ))
    await db_session.commit()
    amount = Decimal("1.12345678")
    key = "mirror-atomic-" + operation + "-" + failure

    async def balances():
        return tuple((await db_session.execute(text(
            "SELECT u.main_balance, u.bonus_balance, b.balance "
            "FROM efhc_core.users u CROSS JOIN efhc_core.bank_balance b "
            "WHERE u.global_id=:gid AND b.key='EFHC_MAIN'"
        ), {"gid": gid})).one())

    async def pair():
        return (await db_session.execute(text(
            "SELECT amount,direction,balance_type,global_id,system_entity,tg_id "
            "FROM efhc_core.efhc_transfers_log WHERE idempotency_key IN (:k,:m)"
        ), {"k": key, "m": "mirror:" + key})).all()

    # Existing read-only autobegin is intentional: rollback must also cover cancellation.
    before = await balances()
    original = tx._insert_log
    calls = []

    async def reject_mirror(db, **kwargs):
        if kwargs.get("system_entity") == "BANK_EFHC":
            calls.append(kwargs)
            if failure == "cancelled":
                raise asyncio.CancelledError()
            raise RuntimeError("synthetic mirror failure")
        return await original(db, **kwargs)

    monkeypatch.setattr(tx, "_insert_log", reject_mirror)
    run = getattr(tx, operation)
    kwargs = dict(global_id=gid, amount=amount, reason="mirror-test", idempotency_key=key)
    if failure == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await run(db_session, **kwargs)
    else:
        with pytest.raises(RuntimeError, match="synthetic mirror failure"):
            await run(db_session, **kwargs)
    assert len(calls) == 1
    assert not db_session.in_transaction()
    assert await balances() == before
    assert await pair() == []
    await db_session.rollback()


    monkeypatch.setattr(tx, "_insert_log", original)
    result = await run(db_session, **kwargs)
    assert result.ok
    rows = await pair()
    assert len(rows) == 2
    user = next(row for row in rows if row.global_id == gid)
    bank = next(row for row in rows if row.system_entity == "BANK_EFHC")
    assert user.amount == bank.amount == amount
    assert user.direction == direction
    assert bank.direction == ("debit" if direction == "credit" else "credit")
    assert user.balance_type == balance_type and bank.balance_type == "main"
    assert bank.global_id is None and bank.tg_id is None
    sign = 1 if direction == "credit" else -1
    expected = list(before)
    expected[0 if balance_type == "main" else 1] += sign * amount
    expected[2] -= sign * amount
    assert await balances() == tuple(expected)
    await db_session.rollback()
    replay = await run(db_session, **kwargs)
    assert replay.detail == "idempotent"
    assert await balances() == tuple(expected)
    assert len(await pair()) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("bonus,expected_parts", [
    ("0", {"main": Decimal("10.12345678")}),
    ("20", {"bonus": Decimal("10.12345678")}),
    ("3.00000001", {"bonus": Decimal("3.00000001"), "main": Decimal("7.12345677")}),
])
async def test_split_spend_exact_payload_and_mirrors(db_session, bonus, expected_parts):
    from app.services import transactions_service as tx

    gid = await _seed_control_bank_and_owner(
        db_session, tg_id=None, main_balance="30", bonus_balance=bonus
    )
    foreign = await _seed_control_bank_and_owner(
        db_session, tg_id=None, main_balance="30", bonus_balance=bonus
    )
    await db_session.execute(text(
        "INSERT INTO efhc_core.bank_balance(key,balance) VALUES ('EFHC_MAIN',1000)"
    ))
    await db_session.commit()
    amount = Decimal("10.12345678")
    key = "split-replay-fixture"
    reason = "task_bonus:owner_ad_fixture"
    kwargs = dict(global_id=gid, amount=amount, reason=reason, idempotency_key=key)

    async def state():
        users = (await db_session.execute(text(
            "SELECT global_id,main_balance,bonus_balance FROM efhc_core.users ORDER BY global_id"
        ))).all()
        bank = (await db_session.execute(text(
            "SELECT balance FROM efhc_core.bank_balance WHERE key='EFHC_MAIN'"
        ))).scalar_one()
        rows = (await db_session.execute(text(
            "SELECT idempotency_key,global_id,system_entity,amount,direction,balance_type,reason "
            "FROM efhc_core.efhc_transfers_log ORDER BY idempotency_key"
        ))).all()
        return users, bank, rows

    first = await tx.spend_user_to_bank_bonus_then_main(db_session, **kwargs)
    assert first.ok
    before = await state()
    assert before[1] == Decimal("1000") + amount
    assert len(before[2]) == 2 * len(expected_parts)
    by_key = {row.idempotency_key: row for row in before[2]}
    for part, value in expected_parts.items():
        user = by_key[f"{key}:{part}"]
        bank = by_key[f"mirror:{key}:{part}"]
        assert user.global_id == gid and user.system_entity is None
        assert bank.global_id is None and bank.system_entity == "BANK_EFHC"
        assert user.amount == bank.amount == value
        assert user.direction == "debit" and bank.direction == "credit"
        assert user.balance_type == part and bank.balance_type == "main"
        assert bank.reason == "mirror:" + reason
    assert next(row for row in before[0] if row.global_id == gid)[1:] == (
        Decimal("30") - expected_parts.get("main", Decimal("0")),
        Decimal(bonus) - expected_parts.get("bonus", Decimal("0")),
    )
    await db_session.rollback()
    replay = await tx.spend_user_to_bank_bonus_then_main(db_session, **kwargs)
    assert replay.detail == "idempotent" and replay.amount == amount
    for change in ({"amount": amount + Decimal("0.00000001")},
                   {"reason": "different-purpose"}, {"global_id": foreign}):
        with pytest.raises(tx.IdempotencyPayloadConflictError):
            await tx.spend_user_to_bank_bonus_then_main(db_session, **(kwargs | change))
        assert await state() == before
        await db_session.rollback()


@pytest.mark.asyncio
async def test_split_spend_second_mirror_failure_rolls_back_every_part(db_session, monkeypatch):
    from app.services import transactions_service as tx

    gid = await _seed_control_bank_and_owner(
        db_session, tg_id=None, main_balance="30", bonus_balance="3"
    )
    await db_session.execute(text(
        "INSERT INTO efhc_core.bank_balance(key,balance) VALUES ('EFHC_MAIN',1000)"
    ))
    await db_session.commit()
    original = tx._insert_log

    async def fail_second_mirror(db, **kwargs):
        if kwargs.get("idk") == "mirror:split-failure:main":
            raise RuntimeError("synthetic second mirror failure")
        return await original(db, **kwargs)

    monkeypatch.setattr(tx, "_insert_log", fail_second_mirror)
    with pytest.raises(RuntimeError, match="second mirror failure"):
        await tx.spend_user_to_bank_bonus_then_main(
            db_session, global_id=gid, amount=Decimal("10.12345678"),
            reason="split-test", idempotency_key="split-failure",
        )
    assert (await db_session.execute(text(
        "SELECT main_balance,bonus_balance FROM efhc_core.users WHERE global_id=:gid"
    ), {"gid": gid})).one() == (Decimal("30"), Decimal("3"))
    assert (await db_session.execute(text(
        "SELECT balance FROM efhc_core.bank_balance WHERE key='EFHC_MAIN'"
    ))).scalar_one() == Decimal("1000")
    assert (await db_session.execute(text(
        "SELECT count(*) FROM efhc_core.efhc_transfers_log"
    ))).scalar_one() == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["credit", "split", "exchange_partial", "exchange_all"])
@pytest.mark.parametrize("damage", ["missing", "wrong_amount"])
async def test_replay_requires_verifiable_bank_mirror(db_session, operation, damage):
    from app.services import transactions_service as tx

    gid = await _seed_control_bank_and_owner(
        db_session, tg_id=None, main_balance="30", bonus_balance="3"
    )
    await db_session.execute(text(
        "UPDATE efhc_core.users SET total_generated_kwh=20 WHERE global_id=:gid"
    ), {"gid": gid})
    await db_session.execute(text(
        "INSERT INTO efhc_core.bank_balance(key,balance) VALUES ('EFHC_MAIN',1000)"
    ))
    await db_session.commit()
    key = "replay-mirror-proof"
    amount = Decimal("10.12345678")
    kwargs = dict(global_id=gid, reason="replay-proof", idempotency_key=key)
    if operation == "credit":
        run = tx.credit_user_from_bank
        kwargs["amount"] = amount
    elif operation == "split":
        run = tx.spend_user_to_bank_bonus_then_main
        kwargs["amount"] = amount
    elif operation == "exchange_partial":
        run = tx.exchange_partial_available_kwh_to_main
        kwargs["amount_kwh"] = amount
    else:
        run = tx.exchange__all__available_kwh_to_main

    first = await run(db_session, **kwargs)
    assert first.ok
    replay = await run(db_session, **kwargs)
    assert replay.detail == "idempotent"
    mirror_key = "mirror:" + key + (":main" if operation == "split" else "")
    if damage == "missing":
        query = "DELETE FROM efhc_core.efhc_transfers_log WHERE idempotency_key=:key"
    else:
        query = "UPDATE efhc_core.efhc_transfers_log SET amount=amount+1 WHERE idempotency_key=:key"
    # Deliberately corrupt only disposable test evidence, never real ledger.
    assert (await db_session.execute(text(query), {"key": mirror_key})).rowcount == 1
    await db_session.commit()

    async def snapshot():
        user = (await db_session.execute(text(
            "SELECT main_balance,bonus_balance,exchanged_kwh_total FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).one()
        bank = (await db_session.execute(text(
            "SELECT balance FROM efhc_core.bank_balance WHERE key='EFHC_MAIN'"
        ))).scalar_one()
        rows = (await db_session.execute(text(
            "SELECT idempotency_key,amount,direction FROM efhc_core.efhc_transfers_log ORDER BY id"
        ))).all()
        return user, bank, rows

    before = await snapshot()
    await db_session.rollback()
    with pytest.raises(tx.LedgerMirrorIntegrityError, match="LEDGER_MIRROR_NOT_VERIFIED"):
        await run(db_session, **kwargs)
    assert await snapshot() == before


@pytest.mark.asyncio
@pytest.mark.parametrize("shape", [
    "no_owner", "provider_only", "bank_with_user", "bank_with_provider",
    "bank_bonus", "unknown_system",
])
async def test_physical_ledger_owner_shape_rejects_invalid_rows(db_session, shape):
    from sqlalchemy.exc import IntegrityError

    gid = await _seed_control_bank_and_owner(db_session, tg_id=None)
    await db_session.commit()
    values = {
        "no_owner": (None, None, None, "main"),
        "provider_only": (None, 123456, None, "main"),
        "bank_with_user": (gid, None, "BANK_EFHC", "main"),
        "bank_with_provider": (None, 123456, "BANK_EFHC", "main"),
        "bank_bonus": (None, None, "BANK_EFHC", "bonus"),
        "unknown_system": (None, None, "OTHER_SYSTEM", "main"),
    }
    global_id, tg_id, entity, balance_type = values[shape]
    statement = text(
        "INSERT INTO efhc_core.efhc_transfers_log "
        "(global_id,tg_id,system_entity,balance_type,amount,direction,reason,idempotency_key) "
        "VALUES (:gid,:tg,:entity,:kind,1,'credit','physical-shape',:key)"
    )
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            await db_session.execute(statement, {
                "gid": global_id, "tg": tg_id, "entity": entity,
                "kind": balance_type, "key": "invalid-" + shape,
            })
    # Both legitimate identities remain writable, including TON-only USER.
    for n, (owner, system, kind) in enumerate([
        (gid, None, "bonus"), (None, "BANK_EFHC", "main"),
    ]):
        await db_session.execute(statement, {
            "gid": owner, "tg": None, "entity": system,
            "kind": kind, "key": f"valid-shape-{n}",
        })
    assert (await db_session.execute(text(
        "SELECT count(*) FROM efhc_core.efhc_transfers_log"
    ))).scalar_one() == 2
    await db_session.rollback()


@pytest.mark.asyncio
async def test_bank_ledger_filters_require_exact_owner_and_rollback_identity(db_session):
    gid = await _seed_control_bank_and_owner(db_session, tg_id=None)
    rows = [
        ("other-bank-owner", {"mirror_for_global_id": int(f"{gid}1")}, True),
        ("nested-bank-owner", {"nested": {"mirror_for_global_id": gid}}, True),
        ("bank-owner-numeric", {"mirror_for_global_id": gid}, True),
        ("bank-owner-legacy", {"mirror_for_global_id": f"{gid:010d}"}, True),
        ("invalid-bank-meta", "invalid json", True),
        ("other-rollback-source", {"rollback_of_transfer_log_id": 771}, False),
        ("nested-rollback-source", {"nested": {"rollback_of_transfer_log_id": 77}}, False),
        ("exact-rollback-source", {"rollback_of_transfer_log_id": 77}, False),
        ("legacy-rollback-source", {"admin_reason": "ROLLBACK:78|BOOKED"}, False),
        ("admin_bank_rollback:79", "invalid json", False),
    ]
    await db_session.execute(text("""
        INSERT INTO efhc_core.efhc_transfers_log
            (global_id, system_entity, amount, direction, balance_type, reason, idempotency_key, meta)
        VALUES (:owner, :system, 1, 'credit', 'main', :key, :key, :meta)
    """), [
        {
            "owner": None if is_bank else gid,
            "system": "BANK_EFHC" if is_bank else None,
            "key": key,
            "meta": json.dumps(meta) if isinstance(meta, dict) else meta,
        }
        for key, meta, is_bank in rows
    ])

    history = await BankService.list_bank_user_transfers(db_session, global_id=gid)
    assert {row.reason for row in history if row.to_global_id == "BANK_EFHC"} == {
        "bank-owner-numeric", "bank-owner-legacy",
    }
    for transfer_id, expected in [
        (77, "exact-rollback-source"),
        (78, "legacy-rollback-source"),
        (79, "admin_bank_rollback:79"),
    ]:
        result = await read_rollback_transfer(
            db_session,
            global_id=gid,
            transfer_log_id=transfer_id,
            compensation_idk=f"admin_bank_rollback:{transfer_id}",
        )
        assert result.one().idempotency_key == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("marker", ["reservation", "processing_key", "payout_ref", "tx_hash"])
async def test_withdraw_cancel_records_intent_and_preserves_payout_evidence_without_refund(db_session, marker):
    from app.crud.admin import admin_withdrawals_crud as payout_crud

    gid = await _seed_control_bank_and_owner(db_session, tg_id=None, main_balance="30")
    await db_session.commit()
    key = "withdraw-cancel-guard-" + marker
    request = await request_withdraw(
        db_session, global_id=gid, amount=Decimal("10"),
        idempotency_key=key, external_address="EQ_TEST_WITHDRAW_DESTINATION",
    )
    if marker == "reservation":
        locked = (await payout_crud.lock_payout_reservation(
            db_session, {"wid": request.id}, SCHEMA_CORE="efhc_core",
        )).one()
        assert locked.status == "PENDING"
        result = await payout_crud.write_payout_reservation(
            db_session, {"wid": request.id, "ik": key + ":payout", "payout_ref": "fixture-reservation"},
            SCHEMA_CORE="efhc_core",
        )
        assert result.rowcount == 1
    else:
        assignments = {
            "processing_key": "processing_idempotency_key=:value",
            "payout_ref": "payout_ref=:value",
            "tx_hash": "tx_hash=:value",
        }
        await db_session.execute(text(
            "UPDATE efhc_core.withdraw_requests SET " + assignments[marker] + " WHERE id=:rid"
        ), {"rid": request.id, "value": "a" * 64 if marker == "tx_hash" else key + ":evidence"})
    await db_session.commit()

    async def snapshot():
        balance = (await db_session.execute(text(
            "SELECT main_balance FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid": gid})).scalar_one()
        row = (await db_session.execute(text(
            "SELECT status,hold_done,refund_done,processing_idempotency_key,payout_ref,tx_hash "
            "FROM efhc_core.withdraw_requests WHERE id=:rid"
        ), {"rid": request.id})).one()
        ledger = (await db_session.execute(text(
            "SELECT idempotency_key,amount,direction FROM efhc_core.efhc_transfers_log ORDER BY id"
        ))).all()
        return balance, row, ledger

    before = await snapshot()
    await db_session.rollback()
    assert before[1].status == "PENDING" and not before[1].refund_done
    requested_at = None
    for _ in range(2):
        result = await cancel_withdraw(db_session, global_id=gid, request_id=request.id)
        assert result.status == "PENDING" and result.cancel_requested
        assert await snapshot() == before
        marker_at = (await db_session.execute(text(
            "SELECT cancel_requested_at FROM efhc_core.withdraw_requests WHERE id=:rid"
        ), {"rid": request.id})).scalar_one()
        assert marker_at is not None
        if requested_at is not None:
            assert marker_at == requested_at
        requested_at = marker_at
        await db_session.rollback()


@pytest.mark.asyncio
async def test_withdraw_cancel_before_reservation_refunds_once_and_blocks_reserve(db_session):
    from app.crud.admin import admin_withdrawals_crud as payout_crud

    gid = await _seed_control_bank_and_owner(db_session, tg_id=None, main_balance="30")
    await db_session.commit()
    key = "withdraw-cancel-before-payout"
    request = await request_withdraw(
        db_session, global_id=gid, amount=Decimal("10"),
        idempotency_key=key, external_address="EQ_TEST_WITHDRAW_DESTINATION",
    )
    for _ in range(2):
        canceled = await cancel_withdraw(db_session, global_id=gid, request_id=request.id)
        assert canceled.status == "CANCELED" and canceled.refund_done
    locked = (await payout_crud.lock_payout_reservation(
        db_session, {"wid": request.id}, SCHEMA_CORE="efhc_core",
    )).one()
    assert locked.status == "CANCELED"
    result = await payout_crud.write_payout_reservation(
        db_session, {"wid": request.id, "ik": key + ":payout", "payout_ref": "fixture-reservation"},
        SCHEMA_CORE="efhc_core",
    )
    assert result.rowcount == 0
    balance = (await db_session.execute(text(
        "SELECT main_balance FROM efhc_core.users WHERE global_id=:gid"
    ), {"gid": gid})).scalar_one()
    assert balance == Decimal("30")
    refunds = (await db_session.execute(text(
        "SELECT amount FROM efhc_core.efhc_transfers_log "
        "WHERE global_id=:gid AND idempotency_key=:key"
    ), {"gid": gid, "key": key + ":refund"})).all()
    assert refunds == [(Decimal("10"),)]
    from app.services.profile_history_service import list_profile_history_page
    from app.services.withdraw_service import list_user_withdraws

    user_page = await list_user_withdraws(db_session, global_id=gid)
    assert all(item.id != request.id for item in user_page.items)
    history = await list_profile_history_page(db_session, global_id=gid, category="withdraw")
    assert all(item.id != request.id for item in history.items)
    # The Admin record and financial refund above remain unchanged.
    await db_session.rollback()


@pytest.mark.asyncio
async def test_temporal_control_exchange_partial_all_and_replay(db_session, monkeypatch):
    """Reproduce the control owner's protected checkpoint, without live spending."""
    from datetime import timedelta
    from app.services import transactions_service as tx
    from app.crud.temporal_energy_projection import project_owner_generation

    gid = await _seed_control_bank_and_owner(db_session, tg_id=None)
    anchor = datetime(2026, 12, 16, 1, 2, 27, 410000, tzinfo=UTC)
    activation = anchor - timedelta(seconds=7720, microseconds=982395)
    first = anchor + timedelta(seconds=100)
    second = first + timedelta(seconds=100)
    stored = Decimal("0.05342903")
    await db_session.execute(text(
        "UPDATE efhc_core.users SET total_generated_kwh=:stored,is_vip=true, "
        "meta=jsonb_build_object('temporal_energy_enabled',true,"
        "'temporal_pre_anchor_vip_pending',true) WHERE global_id=:gid"
    ), {"gid":gid,"stored":stored})
    await db_session.execute(text(
        "INSERT INTO efhc_core.panels "
        "(global_id,public_id,activated_at,expires_at,last_generated_at,generated_kwh) "
        "VALUES (:gid,'PNL-98991005',:activation,:expiry,:anchor,:stored)"
    ), {"gid":gid,"activation":activation,"expiry":activation+timedelta(days=180),
        "anchor":anchor,"stored":stored})
    await db_session.execute(text(
        "INSERT INTO efhc_core.vip_periods "
        "(global_id,vip_from,vip_until,prefix_us) VALUES (:gid,:start,:end,0)"
    ), {"gid":gid,"start":anchor-timedelta(seconds=2737,microseconds=809034),"end":second})
    await db_session.execute(text(
        "INSERT INTO efhc_core.bank_balance(key,balance) VALUES ('EFHC_MAIN',1000)"
    ))
    await db_session.commit()

    async def snapshot():
        row = (await db_session.execute(text(
            "SELECT total_generated_kwh,exchanged_kwh_total,available_kwh,main_balance "
            "FROM efhc_core.users WHERE global_id=:gid"
        ), {"gid":gid})).one()
        bank = (await db_session.execute(text(
            "SELECT balance FROM efhc_core.bank_balance WHERE key='EFHC_MAIN'"
        ))).scalar_one()
        count = (await db_session.execute(text(
            "SELECT count(*) FROM efhc_core.efhc_transfers_log "
            "WHERE idempotency_key IN ('temporal-control-part','mirror:temporal-control-part',"
            "'temporal-control-all','mirror:temporal-control-all')"
        ))).scalar_one()
        await db_session.rollback()
        return row,bank,count

    monkeypatch.setattr(tx,"utcnow",lambda:first)
    expected = (await project_owner_generation(db_session,global_ids=[gid],as_of=first))[gid]
    assert expected.total_generated_kwh == stored + Decimal("0.00074100")
    await db_session.rollback()
    partial = dict(global_id=gid,amount_kwh=Decimal("0.01"),idempotency_key="temporal-control-part")
    assert (await tx.exchange_partial_available_kwh_to_main(db_session,**partial)).ok
    after = await snapshot()
    assert after[0] == (expected.total_generated_kwh,Decimal("0.01"),
                        expected.total_generated_kwh-Decimal("0.01"),Decimal("0.01"))
    assert after[1:] == (Decimal("999.99"),2)
    assert (await tx.exchange_partial_available_kwh_to_main(db_session,**partial)).detail == "idempotent"
    assert await snapshot() == after

    monkeypatch.setattr(tx,"utcnow",lambda:second)
    expected = (await project_owner_generation(db_session,global_ids=[gid],as_of=second))[gid]
    assert expected.total_generated_kwh == stored + Decimal("0.00148200")
    await db_session.rollback()
    all_args = dict(global_id=gid,idempotency_key="temporal-control-all")
    assert (await tx.exchange__all__available_kwh_to_main(db_session,**all_args)).ok
    final = await snapshot()
    assert final[0] == (expected.total_generated_kwh,expected.total_generated_kwh,
                       Decimal("0"),expected.total_generated_kwh)
    assert final[1:] == (Decimal("1000")-expected.total_generated_kwh,4)
    assert (await tx.exchange__all__available_kwh_to_main(db_session,**all_args)).detail == "idempotent"
    assert await snapshot() == final
    panel = (await db_session.execute(text(
        "SELECT generated_kwh,last_generated_at,meta->'temporal_energy_anchor'->>'at' "
        "FROM efhc_core.panels WHERE global_id=:gid"
    ), {"gid":gid})).one()
    assert panel[0] == expected.total_generated_kwh and panel[1] == second
    assert datetime.fromisoformat(panel[2]) == anchor
    await db_session.rollback()


@pytest.mark.asyncio
async def test_energy_deficit_naturally_recovers_without_efhc_debit(db_session, monkeypatch):
    from datetime import timedelta
    from app.services import transactions_service as tx
    from app.crud.temporal_energy_projection import project_owner_generation

    gid = await _seed_control_bank_and_owner(db_session, tg_id=None, main_balance="1")
    t = datetime.now(UTC) - timedelta(seconds=120)
    await db_session.execute(text("""
        UPDATE efhc_core.users SET total_generated_kwh=0.00043480,
            exchanged_kwh_total=0.00044000,
            meta=jsonb_build_object('temporal_energy_enabled',true)
        WHERE global_id=:gid
    """), {"gid": gid})
    await db_session.execute(text("""
        INSERT INTO efhc_core.panels(global_id,public_id,is_active,activated_at,
            expires_at,last_generated_at,generated_kwh)
        VALUES(:gid,'PNL-98991990',true,:t,:expiry,:t,0.00043480)
    """), {"gid": gid, "t": t, "expiry": t + timedelta(days=180)})
    await db_session.execute(text(
        "INSERT INTO efhc_core.bank_balance(key,balance) VALUES('EFHC_MAIN',1000)"
    ))
    await db_session.commit()
    monkeypatch.setattr(tx, "utcnow", lambda: t)
    initial = (await project_owner_generation(db_session, global_ids=[gid], as_of=t))[gid]
    assert initial.energy_balance_kwh == Decimal("-0.00000520")
    assert initial.available_kwh == 0
    await db_session.rollback()
    with pytest.raises(ValueError, match="Недостаточно available_kwh"):
        await tx.exchange_partial_available_kwh_to_main(
            db_session, global_id=gid, amount_kwh=Decimal("0.00000001"),
            idempotency_key="energy-deficit-rejected",
        )
    empty = await tx.exchange__all__available_kwh_to_main(
        db_session, global_id=gid, idempotency_key="energy-deficit-empty",
    )
    assert not empty.ok
    monkeypatch.setattr(tx, "utcnow", lambda: t + timedelta(seconds=2))
    recovered = await tx.exchange__all__available_kwh_to_main(
        db_session, global_id=gid, idempotency_key="energy-deficit-recovered",
    )
    assert recovered.ok and recovered.amount == Decimal("0.00000864")
    state = (await db_session.execute(text("""
        SELECT total_generated_kwh,exchanged_kwh_total,available_kwh,main_balance
        FROM efhc_core.users WHERE global_id=:gid
    """), {"gid": gid})).one()
    assert state == (Decimal("0.00044864"), Decimal("0.00044864"),
                     Decimal("0"), Decimal("1.00000864"))
    assert (await db_session.execute(text("""
        SELECT count(*) FROM efhc_core.efhc_transfers_log
        WHERE idempotency_key IN ('energy-deficit-rejected','energy-deficit-empty')
    """))).scalar_one() == 0
    await db_session.rollback()


@pytest.mark.asyncio
async def test_admin_bonus_aggregate_does_not_return_personal_rows(db_session):
    from app.services.admin.admin_bonus_service import AdminBonusesService
    from app.services.transactions_service import credit_user_bonus_from_bank

    first = await _seed_control_bank_and_owner(db_session, tg_id=None)
    second = await _seed_control_bank_and_owner(db_session, tg_id=None)
    await db_session.commit()
    for owner, amount, reason, key in (
        (first, Decimal("0.01000000"), "task_bonus:aggregate", "aggregate-a"),
        (second, Decimal("0.10000000"), "referral_active_unit", "aggregate-b"),
    ):
        await credit_user_bonus_from_bank(
            db_session, global_id=owner, amount=amount, reason=reason,
            idempotency_key=key,
        )

    aggregate = await AdminBonusesService.list_activity(
        db_session, summary_only=True, limit=1,
    )
    ordinary = await AdminBonusesService.list_activity(db_session)
    assert aggregate.summary == ordinary.summary
    assert aggregate.summary.total_count == 2
    assert Decimal(aggregate.summary.total_amount) == Decimal("0.11000000")
    assert aggregate.items == []
    assert len(ordinary.items) == 2
    personal = await AdminBonusesService.list_activity(db_session, global_id=first)
    assert len(personal.items) == 1
    assert personal.items[0].global_id == f"{first:010d}"
