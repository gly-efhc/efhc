"""PostgreSQL-регрессия единого владельца Shop/payment transaction."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from app import deps
from app.routes import shop_routes
from app.schemas.shop_schemas import ShopOrderExternalIn
from app.services import shop_external_order_service
from app.services.shop_service import ShopFacade
from sqlalchemy import text

pytestmark = pytest.mark.asyncio


async def test_external_order_откатывается_если_intent_creation_падает(
    async_engine,
    db_clean,
    integration_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with integration_session_factory() as db:
        global_id = int(
            (
                await db.execute(
                    text(
                        "INSERT INTO efhc_core.users DEFAULT VALUES "
                        "RETURNING global_id"
                    )
                )
            ).scalar_one()
        )
        await db.execute(
            text(
                """
                INSERT INTO efhc_core.shop_items (
                    sku, title, description, quantity_efhc,
                    is_active, extra, created_at, updated_at
                ) VALUES (
                    'EFHC_PACKAGE_10', 'TX owner', 'integration', 10,
                    TRUE,
                    CAST(:extra AS jsonb), NOW(), NOW()
                )
                """
            ),
            {
                "extra": (
                    '{"item_type":"EFHC_PACKAGE",'
                    '"price_ton":"1.00",'
                    '"pay_currencies":["TON"]}'
                )
            },
        )
        await db.execute(
            text(
                "INSERT INTO efhc_core.shop_items "
                "(sku, title, quantity_efhc, is_active, extra, created_at, updated_at) "
                "VALUES ('EFHC_PACKAGE_CUSTOM', 'Rate fixture', 1, TRUE, "
                "CAST(:extra AS jsonb), NOW(), NOW())"
            ),
            {"extra": (
                '{"item_type":"EFHC_PACKAGE","price_ton":"0.10",'
                '"pay_currencies":["TON"],'
                '"status":"live"}'
            )},
        )
        await db.commit()

        async def wallet_ok(*_args, **_kwargs) -> None:
            return None

        async def intent_boom(*_args, **_kwargs):
            raise RuntimeError("intent creation failed")

        monkeypatch.setattr(deps, "require_wallet_connected", wallet_ok)

        async def primary_wallets(*_args, **_kwargs):
            return [
                SimpleNamespace(
                    wallet_address="UQ_TEST_PRIMARY_WALLET",
                    wallet_app="Tonkeeper",
                    is_primary=True,
                    is_active=True,
                    proof_verified=True,
                )
            ]

        from app.services import wallets_service

        monkeypatch.setattr(
            wallets_service,
            "list_wallets",
            primary_wallets,
        )
        monkeypatch.setattr(
            shop_external_order_service,
            "create_intent_shop_external_in_transaction",
            intent_boom,
        )

        with pytest.raises(RuntimeError, match="intent creation failed"):
            await shop_routes.create_order_external(
                SimpleNamespace(state=SimpleNamespace()),
                ShopOrderExternalIn(
                    sku="EFHC_PACKAGE_10",
                    quantity=1,
                    pay_method="TON",
                ),
                db=db,
                owner=SimpleNamespace(global_id=global_id),
                idempotency_key="shop-uow-pg-001",
                svc=ShopFacade(db),
            )

    async with async_engine.connect() as conn:
        count = int(
            (
                await conn.execute(
                    text(
                        """
                        SELECT COUNT(*)
                        FROM efhc_core.shop_orders
                        WHERE global_id=:global_id
                          AND idempotency_key='shop-uow-pg-001'
                        """
                    ),
                    {"global_id": global_id},
                )
            ).scalar_one()
        )
    assert count == 0


async def test_crud_savepoint_сохраняет_предыдущую_root_mutation(
    async_engine,
    db_clean,
    integration_session_factory,
) -> None:
    from app.crud.tasks_crud import create_task

    async with integration_session_factory() as db:
        await create_task(
            db,
            {
                "code": "crud-savepoint-pg",
                "title": "Базовая задача",
                "type": "custom",
                "active": True,
                "bonus_efhc": 0,
                "limit_per_user": 1,
                "performed_count": 0,
            },
        )
        await db.commit()

    async with integration_session_factory() as db:
        global_id = int(
            (
                await db.execute(
                    text(
                        "INSERT INTO efhc_core.users (username) "
                        "VALUES ('crud_savepoint_owner') RETURNING global_id"
                    )
                )
            ).scalar_one()
        )
        with pytest.raises(ValueError, match="integrity violation"):
            await create_task(
                db,
                {
                    "code": "crud-savepoint-pg",
                    "title": "Дубликат",
                    "type": "custom",
                    "active": True,
                    "bonus_efhc": 0,
                    "limit_per_user": 1,
                    "performed_count": 0,
                },
            )
        await db.commit()

    async with async_engine.connect() as conn:
        owner_count = int(
            (
                await conn.execute(
                    text(
                        "SELECT COUNT(*) FROM efhc_core.users "
                        "WHERE global_id=:global_id"
                    ),
                    {"global_id": global_id},
                )
            ).scalar_one()
        )
    assert owner_count == 1


async def test_admin_order_analytics_only_confirmed_currency_evidence(
    async_engine, db_clean, integration_session_factory,
) -> None:
    from decimal import Decimal
    from app.services.shop_service import admin_order_status_counters

    async with integration_session_factory() as db:
        owner = (await db.execute(text("INSERT INTO efhc_core.users DEFAULT VALUES RETURNING global_id"))).scalar_one()
        for asset, value, tx_hash, state in (
            ("TON", "2.50", "a" * 64, "CONFIRMED"),
            ("USDT", "3.75", "b" * 64, "CONFIRMED"),
            ("TON", "99", "c" * 64, "PENDING"),
        ):
            iid = (await db.execute(text("""
                INSERT INTO efhc_core.payment_intents
                    (global_id,purpose,asset,amount_asset_d8,efhc_amount_d8,status,
                     idempotency_key,payload,to_address,external_tx_hash,created_at,expires_at,updated_at)
                VALUES (:owner,'shop_external',:asset,:amount,10,:state,
                        :key,:payload,:receiver,:tx,NOW(),NOW()+interval '1 hour',NOW())
                RETURNING id
            """), {"owner": owner, "asset": asset, "amount": Decimal(value), "state": state,
                   "key": "intent-" + tx_hash[0], "payload": "intent-" + tx_hash[0], "receiver": "0:" + "22" * 32, "tx": tx_hash})).scalar_one()
            await db.execute(text("""
                INSERT INTO efhc_core.shop_orders(global_id,type,status,quantity_efhc,expected_amount,
                    tx_hash,idempotency_key,extra,created_at,updated_at)
                VALUES (:owner,'EFHC','PAID_AUTO',10,:amount,:tx,:key,
                    jsonb_build_object('payment_method',CAST(:asset AS text),'intent_id',CAST(:iid AS text)),
                    NOW(),NOW())
            """), {"owner": owner,"amount": Decimal(value),"tx": tx_hash,"key": "order-"+tx_hash[0],
                   "asset": asset,"iid": str(iid)})
        await db.execute(text("""
            INSERT INTO efhc_core.shop_orders(global_id,type,status,expected_amount,idempotency_key,extra,created_at,updated_at)
            VALUES (:owner,'NFT','PAID_PENDING_MANUAL',800,'order-vip',
                CAST(:vip_extra AS jsonb),NOW(),NOW()),
                (:owner,'NFT','PENDING',900,'unpaid',CAST(:unpaid_extra AS jsonb),NOW(),NOW())
        """), {"owner": owner, "vip_extra": '{"payment_method":"EFHC","sku":"EFHC_VIP_NFT","request_quantity":1}',
               "unpaid_extra": '{"payment_method":"EFHC"}'})
        for bal, amount in (("bonus", "200"), ("main", "600")):
            await db.execute(text("""
                INSERT INTO efhc_core.efhc_transfers_log(global_id,amount,direction,balance_type,reason,idempotency_key,meta)
                VALUES (:owner,:amount,'debit',:bal,'shop:EFHC_VIP_NFT',:key,
                    CAST(:meta AS jsonb))
            """), {"owner": owner,"amount": Decimal(amount),"bal": bal,"key": "order-vip:"+bal,
                   "meta": '{"item_code":"EFHC_VIP_NFT","qty":1}' })
        result = (await admin_order_status_counters(db))["analytics"]
        assert result["confirmed_count"] == 3
        assert result["packages_count"] == 2
        assert result["vip_count"] == result["awaiting_nft_count"] == 1
        assert Decimal(result["gram_revenue"]) == Decimal("2.50")
        assert Decimal(result["usdt_revenue"]) == Decimal("3.75")
        assert Decimal(result["internal_efhc"]) == Decimal("800")


async def test_vip_nft_decision_status_binding_has_one_postgresql_type(
    db_clean, integration_session_factory,
) -> None:
    """Match the real #601 asyncpg ambiguity at the actual write boundary."""
    from app.crud.admin.admin_vip_nft_crud import write_nft_order_decision

    async with integration_session_factory() as db:
        owner = (await db.execute(text("INSERT INTO efhc_core.users DEFAULT VALUES RETURNING global_id"))).scalar_one()
        for status in ("APPROVED", "REJECTED"):
            order = (await db.execute(text("""
                INSERT INTO efhc_core.shop_orders(global_id,type,status,expected_amount,idempotency_key,extra,created_at,updated_at)
                VALUES (:owner,'NFT','PAID_PENDING_MANUAL',800,:key,CAST(:extra AS jsonb),NOW(),NOW())
                RETURNING id
            """), {"owner": owner, "key": "vip-decision-bind-" + status, "extra": '{"payment_method":"EFHC"}'})).scalar_one()
            await write_nft_order_decision(db, {"order_id": order, "status": status, "extra": '{"nft_delivery":{"decision":"confirmed"}}'})
            row = (await db.execute(text("SELECT status, fulfilled_at, extra FROM efhc_core.shop_orders WHERE id=:id"), {"id": order})).mappings().one()
            assert row["status"] == status
            assert (row["fulfilled_at"] is not None) == (status == "APPROVED")
            assert row["extra"]["nft_delivery"]["decision"] == "confirmed"

async def test_retired_admin_order_fulfill_and_automatic_package(
    db_clean,
    integration_session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import hashlib
    import time
    from decimal import Decimal

    from app.deps import VerifiedAdminPrincipal
    from app.routes.admin_shop_routes import router as admin_shop_router
    from app.services import (
        shop_service, wallets_service, watcher_service,
    )
    from app.services.admin.admin_rbac import (
        EFHC_SUPERADMIN_GLOBAL_ID,
        AdminRole,
    )
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    sender = "0:" + "22" * 32
    recipient = "0:" + "11" * 32
    key = "fixture-auto-package-no-manual"

    async def wallet_ok(*_args, **_kwargs):
        return None

    async def primary_wallets(*_args, **_kwargs):
        return [SimpleNamespace(
            wallet_address=sender, wallet_app="Tonkeeper",
            is_primary=True, is_active=True, proof_verified=True,
        )]

    monkeypatch.setattr(deps, "require_wallet_connected", wallet_ok)
    monkeypatch.setattr(
        wallets_service, "list_wallets", primary_wallets,
    )
    monkeypatch.setattr(
        shop_service.settings, "TON_MAIN_WALLET", recipient,
    )
    monkeypatch.setattr(watcher_service, "TON_MAIN_WALLET", recipient)
    monkeypatch.setattr(
        watcher_service,
        "_dispatch_shop_notifications_after_settlement", wallet_ok,
    )
    async with integration_session_factory() as db:
        gid = int((await db.execute(text(
            "INSERT INTO efhc_core.users (main_balance, bonus_balance) "
            "VALUES (100,10) RETURNING global_id"
        ))).scalar_one())
        for sku, quantity, price in (
            ("EFHC_PACKAGE_10", 10, "1.00"),
            ("EFHC_PACKAGE_CUSTOM", 1, "0.10"),
        ):
            await db.execute(text(
                "INSERT INTO efhc_core.shop_items "
                "(sku,title,quantity_efhc,is_active,extra,created_at,"
                "updated_at) VALUES (:sku,:sku,:qty,TRUE,"
                "CAST(:extra AS jsonb),NOW(),NOW())"
            ), {
                "sku": sku, "qty": quantity,
                "extra": (
                    '{"item_type":"EFHC_PACKAGE","status":"live",'
                    '"price_ton":"' + price + '",'
                    '"pay_currencies":["TON"]}'
                ),
            })
        await db.commit()
        created = await shop_routes.create_order_external(
            SimpleNamespace(state=SimpleNamespace()),
            ShopOrderExternalIn(
                sku="EFHC_PACKAGE_10", quantity=1, pay_method="TON",
            ),
            db=db, owner=SimpleNamespace(global_id=gid),
            idempotency_key=key, svc=ShopFacade(db),
        )
        order_id = int(created.order["id"])
        memo = created.pay["memo"]

        app = FastAPI()
        app.include_router(admin_shop_router)

        async def admin():
            return VerifiedAdminPrincipal(
                global_id=EFHC_SUPERADMIN_GLOBAL_ID, admin_id=1,
                role=AdminRole.SUPERADMIN, is_admin=True,
                auth_source="fixture",
            )

        async def get_fixture_db():
            return db

        app.dependency_overrides[deps.get_db] = get_fixture_db
        app.dependency_overrides[deps.require_admin] = admin
        app.dependency_overrides[deps.require_admin_write] = admin

        async def snapshot():
            row = (await db.execute(text(
                "SELECT o.status, o.paid_at, u.main_balance,"
                "u.bonus_balance FROM efhc_core.shop_orders o "
                "JOIN efhc_core.users u ON o.global_id=u.global_id "
                "WHERE o.id=:oid"
            ), {"oid": order_id})).one()
            ledger = (await db.execute(text(
                "SELECT direction, global_id, system_entity, amount, "
                "reason FROM efhc_core.efhc_transfers_log "
                "ORDER BY id"
            ))).all()
            return tuple(row), [tuple(entry) for entry in ledger]

        before = await snapshot()
        assert before[0] == ("PENDING", None, 100, 10)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            endpoint = f"/admin/shop/orders/{order_id}/force-fulfill"
            for _ in range(2):
                rejected = await client.post(
                    endpoint, json={"reason": "fixture"},
                    headers={"Idempotency-Key": "retired-order-test"},
                )
                assert rejected.status_code in (404, 405)
            assert await snapshot() == before

            incoming = watcher_service.IncomingTx(
                tx_hash=hashlib.sha256(key.encode()).hexdigest(),
                from_address=sender, to_address=recipient,
                amount=Decimal("1"), memo=memo, utime=int(time.time()),
                asset="TON", jetton_master="",
                amount_asset=Decimal("0"),
            )
            result = await watcher_service.process_incoming_tx(
                db, incoming,
            )
            await db.commit()
            assert result == watcher_service.STATUS_PAID_AUTO
            paid = await snapshot()
            assert paid[0][0] == "PAID_AUTO"
            assert paid[0][1] is not None
            assert paid[0][2:] == (110, 10)
            credits = paid[1][len(before[1]):]
            assert len(credits) == 2
            assert ("credit", gid, None, 10,
                    "shop_external_efhc_confirm") in credits
            assert ("debit", None, "BANK_EFHC", 10,
                    "mirror:shop_external_efhc_confirm") in credits

            await watcher_service.process_incoming_tx(db, incoming)
            await db.commit()
            repeated = await client.post(
                endpoint, json={"reason": "fixture"},
                headers={"Idempotency-Key": "retired-order-test"},
            )
            assert repeated.status_code in (404, 405)
            assert await snapshot() == paid

