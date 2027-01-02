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
                "(sku, title, quantity_efhc, is_active, extra, "
                "created_at, updated_at) "
                "VALUES ('EFHC_PACKAGE_CUSTOM', 'Rate fixture', "
                "1, TRUE, "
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

        with pytest.raises(
            RuntimeError, match="intent creation failed",
        ):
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
                        "VALUES ('crud_savepoint_owner') "
                        "RETURNING global_id"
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

    from app.services.shop_service import (
        admin_list_orders, admin_order_status_counters,
    )
    from sqlalchemy import event

    async with integration_session_factory() as db:
        owner = int((await db.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES "
            "RETURNING global_id"
        ))).scalar_one())
        foreign = int((await db.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES "
            "RETURNING global_id"
        ))).scalar_one())

        for asset, value, atomic, tx, state, version, lock in (
            ("TON", "123456789.23456789", "123456789234567891",
             "a" * 64, "CONFIRMED", 2, True),
            ("USDT", "3.75", "3750000",
             "b" * 64, "CONFIRMED", 2, True),
            ("TON", "2.50", None,
             "c" * 64, "CONFIRMED", 1, True),
            ("TON", "99", "99000000000",
             "d" * 64, "PENDING", 2, True),
            ("TON", "98", "98000000000",
             "e" * 64, "CONFIRMED", 2, False),
        ):
            iid = int((await db.execute(text("""
                INSERT INTO efhc_core.payment_intents
                    (global_id,purpose,asset,amount_asset_d8,
                     efhc_amount_d8,status,idempotency_key,payload,
                     to_address,external_tx_hash,created_at,
                     expires_at,updated_at)
                VALUES (:owner,'shop_external',:asset,:amount,10,
                        :state,:key,:payload,:receiver,:tx,NOW(),
                        NOW()+interval '1 hour',NOW())
                RETURNING id
            """), {
                "owner": owner, "asset": asset,
                "amount": Decimal(value), "state": state,
                "key": "intent-" + tx[0],
                "payload": "placeholder-" + tx[0],
                "receiver": "0:" + "22" * 32, "tx": tx,
            })).scalar_one())
            payload = (
                f"EFHC2:shop_external:{iid}:G{owner:010d}:"
                f"{asset}:{atomic}" if version == 2 else
                f"EFHC:shop_external:{iid}:G{owner:010d}"
            )
            await db.execute(text(
                "UPDATE efhc_core.payment_intents SET payload=:payload "
                "WHERE id=:iid"
            ), {"payload": payload, "iid": iid})
            oid = int((await db.execute(text("""
                INSERT INTO efhc_core.shop_orders
                    (global_id,type,status,quantity_efhc,
                     expected_amount,tx_hash,idempotency_key,extra,
                     created_at,updated_at,paid_at)
                VALUES (:owner,'EFHC','PAID_AUTO',10,999,:tx,:key,
                    jsonb_build_object(
                        'payment_method',CAST(:asset AS text),
                        'intent_id',CAST(:iid AS text)),
                    NOW(),NOW(),NOW())
                RETURNING id
            """), {
                "owner": owner, "tx": tx, "key": "order-" + tx[0],
                "asset": asset, "iid": str(iid),
            })).scalar_one())
            if lock:
                await db.execute(text("""
                    INSERT INTO efhc_core.tx_hash_locks
                        (tx_hash,purpose,intent_id,order_id,global_id,
                         trusted_operation_at,server_first_seen_at,
                         created_at)
                    VALUES (:tx,'shop_external',:iid,:oid,:owner,
                            NOW(),NOW(),NOW())
                """), {
                    "tx": tx, "iid": iid, "oid": oid, "owner": owner,
                })

        for n in range(22):
            valid = n != 21
            status = "REJECTED" if n == 0 else "PAID_PENDING_MANUAL"
            key = f"order-vip-{n}"
            await db.execute(text("""
                INSERT INTO efhc_core.shop_orders
                    (global_id,type,status,expected_amount,
                     idempotency_key,extra,created_at,updated_at)
                VALUES (:owner,'NFT',:status,800,:key,
                    CAST(:extra AS jsonb),NOW(),NOW())
            """), {
                "owner": owner, "status": status, "key": key,
                "extra": '{"payment_method":"EFHC",'
                         '"sku":"EFHC_VIP_NFT","request_quantity":1}',
            })
            for bal, amount in (("bonus", "200"), ("main", "600")):
                meta = (
                    '{"item_code":"EFHC_VIP_NFT","qty":1}'
                    if valid or bal == "bonus" else '{}'
                )
                await db.execute(text("""
                    INSERT INTO efhc_core.efhc_transfers_log
                        (global_id,amount,direction,balance_type,
                         reason,idempotency_key,meta)
                    VALUES (:owner,:amount,'debit',:bal,
                        'shop:EFHC_VIP_NFT',:key,CAST(:meta AS jsonb))
                """), {
                    "owner": owner, "amount": Decimal(amount),
                    "bal": bal, "key": key + ":" + bal, "meta": meta,
                })
        for n in range(51):
            await db.execute(text("""
                INSERT INTO efhc_core.shop_orders
                    (global_id,type,status,expected_amount,
                     idempotency_key,extra,created_at,updated_at,
                     paid_at)
                VALUES (:owner,'NFT','PENDING',900,:key,
                    '{"payment_method":"EFHC"}'::jsonb,NOW(),NOW(),
                    NOW())
            """), {"owner": owner, "key": f"unpaid-{n}"})

        calls = []

        def count_query(*args):
            calls.append(args[2])

        event.listen(
            async_engine.sync_engine, "before_cursor_execute",
            count_query,
        )
        try:
            result = (await admin_order_status_counters(
                db, analytics_only=True,
            ))["analytics"]
            assert len(calls) == 1
            calls.clear()
            legacy = await admin_order_status_counters(db)
            assert len(calls) == 3
            assert legacy["analytics"] == result
        finally:
            event.remove(
                async_engine.sync_engine,
                "before_cursor_execute", count_query,
            )
        assert result["confirmed_count"] == 24
        assert result["packages_count"] == 3
        assert result["vip_count"] == 21
        assert result["awaiting_nft_count"] == 20
        assert result["gram_revenue"] == "123456791.734567891"
        assert result["gram_legacy_count"] == 1
        assert result["usdt_revenue"] == "3.750000"
        assert result["internal_efhc"] == "16800.00000000"
        assert result["refund_evidence_available"] is False

        first = await admin_list_orders(
            db, limit=20, paid_only=True, global_id=owner,
        )
        second = await admin_list_orders(
            db, limit=20, paid_only=True, global_id=owner,
            cursor=first["next_cursor"],
        )
        rows = first["items"] + second["items"]
        assert len(first["items"]) == 20
        assert len(second["items"]) == 4
        assert second["next_cursor"] is None
        assert len({row["id"] for row in rows}) == 24
        assert all(row["global_id"] == f"{owner:010d}" for row in rows)
        assert any(
            row["paid_amount"] == "123456789.234567891" for row in rows
        )
        rejected = next(
            row for row in rows if row["status"] == "REJECTED"
        )
        assert rejected["paid_amount"] == "800.00000000"
        assert rejected["paid_at"] is not None
        detail = await admin_list_orders(
            db, limit=1, paid_only=True, order_id=int(rejected["id"]),
        )
        assert detail["items"] == [rejected]
        assert (await admin_list_orders(
            db, limit=20, paid_only=True, global_id=foreign,
        ))["items"] == []


async def test_vip_nft_decision_status_binding_has_one_postgresql_type(
    db_clean, integration_session_factory,
) -> None:
    """Verify the real #601 asyncpg decision write boundary."""
    from app.crud.admin.admin_vip_nft_crud import (
        write_nft_order_decision,
    )

    async with integration_session_factory() as db:
        owner = (await db.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES RETURNING "
            "global_id"
        ))).scalar_one()
        for status in ("APPROVED", "REJECTED"):
            order = (await db.execute(text("""
                INSERT INTO efhc_core.shop_orders
                    (global_id,type,status,expected_amount,
                     idempotency_key,extra,created_at,updated_at)
                VALUES (:owner,'NFT','PAID_PENDING_MANUAL',800,
                    :key,CAST(:extra AS jsonb),NOW(),NOW())
                RETURNING id
            """), {
                "owner": owner, "key": "vip-decision-bind-" + status,
                "extra": '{"payment_method":"EFHC"}',
            })).scalar_one()
            await write_nft_order_decision(db, {
                "order_id": order, "status": status,
                "extra": '{"nft_delivery":{"decision":"confirmed"}}',
            })
            row = (await db.execute(text(
                "SELECT status, fulfilled_at, extra "
                "FROM efhc_core.shop_orders WHERE id=:id"
            ), {"id": order})).mappings().one()
            assert row["status"] == status
            assert (row["fulfilled_at"] is not None) == (
                status == "APPROVED"
            )
            assert row["extra"]["nft_delivery"]["decision"] == (
                "confirmed"
            )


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

            # Same memo, amount and destination do not prove the payer.
            wrong = watcher_service.IncomingTx(
                tx_hash=hashlib.sha256(
                    (key + "-wrong-payer").encode()
                ).hexdigest(),
                from_address="0:" + "33" * 32, to_address=recipient,
                amount=Decimal("1"), memo=memo, utime=int(time.time()),
                asset="TON", jetton_master="",
                amount_asset=Decimal("0"),
            )
            wrong_result = await watcher_service.process_incoming_tx(
                db, wrong
            )
            assert wrong_result == watcher_service.STATUS_PENDING_MANUAL
            await db.commit()
            assert await snapshot() == before
            assert (await db.execute(text(
                "SELECT count(*) FROM efhc_core.tx_hash_locks "
                "WHERE tx_hash=:hash"
            ), {"hash": wrong.tx_hash})).scalar_one() == 0
            assert (await db.execute(text(
                "SELECT last_error FROM efhc_core.ton_inbox_logs "
                "WHERE tx_hash=:hash"
            ), {"hash": wrong.tx_hash})).scalar_one() == (
                "SHOP_PAYER_MISMATCH"
            )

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



async def test_legacy_nft_memo_never_creates_unproven_paid_order(
    db_clean, integration_session_factory, monkeypatch,
) -> None:
    import hashlib
    import time
    from decimal import Decimal

    from app.services import watcher_service as watcher
    from app.domain.finance.ton_assets import EFHC_JETTON_MASTER_ADDRESS

    recipient = "0:" + "31" * 32
    sender = "0:" + "32" * 32
    master = EFHC_JETTON_MASTER_ADDRESS
    monkeypatch.setattr(watcher, "TON_MAIN_WALLET", recipient)
    async with integration_session_factory() as db:
        owner = int((await db.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES "
            "RETURNING global_id"
        ))).scalar_one())
        await db.commit()
        for asset, amount, raw_amount in (
            ("TON", "0.000000001", "0"),
            ("JETTON", "0", "1"),
        ):
            tx = watcher.IncomingTx(
                tx_hash=hashlib.sha256(asset.encode()).hexdigest(),
                from_address=sender, to_address=recipient,
                amount=Decimal(amount),
                memo=f"SKU:NFT_VIP|Q:1|GID:{owner:010d}",
                utime=int(time.time()), asset=asset,
                jetton_master=master if asset == "JETTON" else "",
                amount_asset=Decimal(raw_amount),
            )
            result = await watcher.process_incoming_tx(db, tx)
            await db.commit()
            assert result == watcher.STATUS_PENDING_MANUAL
            assert (await db.execute(text(
                "SELECT count(*) FROM efhc_core.shop_orders "
                "WHERE global_id=:owner"
            ), {"owner": owner})).scalar_one() == 0
            assert (await db.execute(text(
                "SELECT count(*) FROM efhc_core.tx_hash_locks "
                "WHERE tx_hash=:hash"
            ), {"hash": tx.tx_hash})).scalar_one() == 0
            assert (await db.execute(text(
                "SELECT last_error FROM efhc_core.ton_inbox_logs "
                "WHERE tx_hash=:hash"
            ), {"hash": tx.tx_hash})).scalar_one() == (
                "legacy_sku_nft_requires_payment_intent"
            )


async def test_nft_issuance_requires_proven_payment_and_keeps_history(
    db_clean, integration_session_factory, monkeypatch,
) -> None:
    from unittest.mock import AsyncMock
    from app.services.admin import admin_vip_nft_service as service

    outbound = AsyncMock()
    monkeypatch.setattr(service, "verify_nft_delivery_recipient",
                        outbound)
    monkeypatch.setattr(service.AdminLogger, "write", AsyncMock())
    async with integration_session_factory() as db:
        owner = int((await db.execute(text(
            "INSERT INTO efhc_core.users DEFAULT VALUES "
            "RETURNING global_id"
        ))).scalar_one())
        ids = {}
        for label, status in (
            ("fake", "PAID_PENDING_MANUAL"),
            ("historic", "APPROVED"),
            ("proven", "PAID_PENDING_MANUAL"),
        ):
            ids[label] = int((await db.execute(text("""
                INSERT INTO efhc_core.shop_orders
                    (global_id,type,status,expected_amount,
                     idempotency_key,extra)
                VALUES (:owner,'NFT',:status,800,:key,
                    CAST(:extra AS jsonb))
                RETURNING id
            """), {"owner": owner, "status": status,
                   "key": label, "extra": ('{"payment_method":"EFHC",'
                    '"sku":"EFHC_VIP_NFT","request_quantity":1,'
                    '"delivery_wallet_address":"0:' + "a"*64 + '"}')})).scalar_one())
        for balance, amount in (("bonus", 200), ("main", 600)):
            await db.execute(text("""
                INSERT INTO efhc_core.efhc_transfers_log
                    (global_id,amount,direction,balance_type,reason,
                     idempotency_key,meta)
                VALUES (:owner,:amount,'debit',:balance,
                    'shop:EFHC_VIP_NFT',:key,CAST(:meta AS jsonb))
            """), {"owner": owner, "amount": amount,
                   "balance": balance, "key": "proven:" + balance,
                   "meta": '{"item_code":"EFHC_VIP_NFT","qty":1}'})
        await db.commit()  # committed proof before outside-lock lookup
        page = await service.list_vip_nft_requests(
            db, global_id=owner,
        )
        assert {int(row["id"]) for row in page["items"]} == {
            ids["historic"], ids["proven"],
        }
        assert page["counts"]["waiting"] == 1
        assert page["counts"]["issued"] == 1
        with pytest.raises(ValueError, match="NFT_REQUEST_PAYMENT_UNPROVEN"):
            await service.decide_vip_nft_request(
                db, order_id=ids["fake"], decision="issued",
                reason="fixture", actor_global_id=owner,
                delivery_tx_hash="a" * 64,
            )
        outbound.assert_not_awaited()
        proven = await service.decide_vip_nft_request(
            db, order_id=ids["proven"], decision="issued",
            reason="fixture", actor_global_id=owner,
            delivery_tx_hash="b" * 64,
        )
        assert proven["status"] == "APPROVED"
        outbound.assert_awaited_once()
        states = (await db.execute(text(
            "SELECT id,status FROM efhc_core.shop_orders "
            "WHERE global_id=:owner"
        ), {"owner": owner})).all()
        assert dict(states) == {
            ids["fake"]: "PAID_PENDING_MANUAL",
            ids["historic"]: "APPROVED",
            ids["proven"]: "APPROVED",
        }

@pytest.mark.parametrize(
    ("case", "expected_note"),
    [
        ("expired", None),
        ("expired-usdt", None),
        ("pending", None),
        ("late", "INTENT_EXPIRED"),
        ("canceled", "INTENT_NOT_PENDING"),
        ("old", "FINANCIAL_EXECUTION_WINDOW_EXPIRED"),
        ("wrong-payer", "SHOP_PAYER_MISMATCH"),
        ("link-conflict", "SHOP_TAIL_LINK_MISMATCH"),
        ("historical-clock", None),
        ("historical-expired", None),
        ("historical-expired-usdt", None),
        ("historical-address-bounce", None),
        ("historical-address-nonbounce", None),
        ("expired-snapshot-friendly", None),
        ("wrong-destination", "DESTINATION_MISMATCH"),
        ("invalid-destination", "DESTINATION_MISMATCH"),
        ("wrong-destination-snapshot", "SHOP_TAIL_LINK_MISMATCH"),
        ("historical-canceled", "INTENT_NOT_PENDING"),
        ("historical-unrelated-note", "SHOP_PAYER_MISMATCH"),
    ],
)
async def test_timely_shop_tail_settlement(
    case, expected_note, db_clean, integration_session_factory,
    monkeypatch,
):
    """Expiry releases checkout, but only a proven timely tail can credit."""
    import hashlib
    from datetime import timedelta
    from decimal import Decimal

    from app.crud.payment_intents_crud import expire_shop_intents
    from app.domain.finance.ton_assets import USDT_JETTON_MASTER_ADDRESS
    from app.lib.time import utcnow
    from app.lib.ton_address import to_friendly_ton_address
    from app.services import shop_service, wallets_service, watcher_service

    sender = "0:" + "22" * 32
    recipient = "0:" + "11" * 32
    configured_recipient = (
        to_friendly_ton_address(
            recipient, bounceable=case == "historical-address-bounce"
        )
        if case.startswith("historical-address-") else recipient
    )
    key = "fixture-shop-timely-tail-" + case
    asset = "USDT" if case.endswith("-usdt") else "TON"

    async def wallet_ok(*_args, **_kwargs):
        return None

    async def primary_wallets(*_args, **_kwargs):
        return [SimpleNamespace(
            wallet_address=sender, wallet_app="Tonkeeper",
            is_primary=True, is_active=True, proof_verified=True,
        )]

    monkeypatch.setattr(deps, "require_wallet_connected", wallet_ok)
    monkeypatch.setattr(wallets_service, "list_wallets", primary_wallets)
    monkeypatch.setattr(
        shop_service.settings, "TON_MAIN_WALLET", configured_recipient
    )
    monkeypatch.setattr(
        watcher_service, "TON_MAIN_WALLET", configured_recipient
    )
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
                    '"price_usdt":"' + price + '",'
                    '"pay_currencies":["TON","USDT"]}'
                ),
            })
        await db.commit()
        created = await shop_routes.create_order_external(
            SimpleNamespace(state=SimpleNamespace()),
            ShopOrderExternalIn(
                sku="EFHC_PACKAGE_10", quantity=1, pay_method=asset,
            ),
            db=db, owner=SimpleNamespace(global_id=gid),
            idempotency_key=key, svc=ShopFacade(db),
        )
        oid = int(created.order["id"])
        memo = created.pay["memo"]
        issued = utcnow().replace(microsecond=0) - (
            timedelta(days=11) if case == "old" else timedelta(hours=2)
        )
        deadline = issued + timedelta(minutes=15)
        await db.execute(text(
            "UPDATE efhc_core.payment_intents "
            "SET created_at=:issued,expires_at=:deadline "
            "WHERE idempotency_key=:key AND global_id=:gid"
        ), {"issued": issued, "deadline": deadline, "key": key, "gid": gid})
        if case not in {"pending", "historical-clock"}:
            assert await expire_shop_intents(db) == 1
        if case in {"canceled", "historical-canceled"}:
            await db.execute(text(
                "UPDATE efhc_core.payment_intents SET status='CANCELED' "
                "WHERE idempotency_key=:key AND global_id=:gid"
            ), {"key": key, "gid": gid})
            await db.execute(text(
                "UPDATE efhc_core.shop_orders SET status='CANCELED' "
                "WHERE id=:oid"
            ), {"oid": oid})
        if case == "link-conflict":
            await db.execute(text(
                "UPDATE efhc_core.shop_orders "
                "SET extra=jsonb_set(extra,'{intent_id}','99999999'::jsonb)"
                " WHERE id=:oid"
            ), {"oid": oid})
        if case in {"wrong-destination", "invalid-destination"}:
            wrong_receiver = (
                "0:" + "44" * 32 if case == "wrong-destination"
                else "invalid_wallet"
            )
            await db.execute(text(
                "UPDATE efhc_core.payment_intents SET to_address=:recipient "
                "WHERE idempotency_key=:key AND global_id=:gid"
            ), {"recipient": wrong_receiver, "key": key, "gid": gid})
        if case in {"expired-snapshot-friendly", "wrong-destination-snapshot"}:
            snapshot_receiver = to_friendly_ton_address(
                recipient if case == "expired-snapshot-friendly"
                else "0:" + "44" * 32,
                bounceable=False,
            )
            await db.execute(text(
                "UPDATE efhc_core.shop_orders "
                "SET extra=jsonb_set(extra,'{to_address}',"
                "to_jsonb(CAST(:recipient AS text))) WHERE id=:oid"
            ), {"recipient": snapshot_receiver, "oid": oid})
        await db.commit()

        paid = deadline if case == "late" else issued + timedelta(minutes=10)
        tx = watcher_service.IncomingTx(
            tx_hash=hashlib.sha256(key.encode()).hexdigest(),
            from_address=("0:" + "33" * 32 if case == "wrong-payer"
                          else sender),
            to_address=recipient, amount=Decimal("1"),
            memo=(
                "JETTON_TRANSFER|FORWARD_PAYLOAD=" + memo
                if asset == "USDT" else memo
            ),
            utime=int(paid.timestamp()),
            asset="JETTON" if asset == "USDT" else "TON",
            jetton_master=(
                USDT_JETTON_MASTER_ADDRESS if asset == "USDT" else ""
            ),
            amount_asset=Decimal("1000000" if asset == "USDT" else "0"),
        )

        async def snapshot():
            row = (await db.execute(text(
                "SELECT p.status,o.status,p.external_tx_hash,o.tx_hash,"
                "o.paid_at,u.main_balance,u.bonus_balance "
                "FROM efhc_core.payment_intents p "
                "JOIN efhc_core.shop_orders o ON o.global_id=p.global_id "
                "AND o.idempotency_key=p.idempotency_key "
                "JOIN efhc_core.users u ON u.global_id=p.global_id "
                "WHERE o.id=:oid"
            ), {"oid": oid})).one()
            ledger = (await db.execute(text(
                "SELECT direction,global_id,system_entity,amount,reason "
                "FROM efhc_core.efhc_transfers_log ORDER BY id"
            ))).all()
            return tuple(row), [tuple(entry) for entry in ledger]

        before = await snapshot()
        if case.startswith("historical-"):
            prior_status = watcher_service.STATUS_PENDING_MANUAL
            prior_note = (
                "SHOP_CONFIRMATION_WINDOW_EXPIRED"
                if case == "historical-clock"
                else ("SHOP_PAYER_MISMATCH"
                      if case == "historical-unrelated-note"
                      else "INTENT_NOT_PENDING")
            )
            if case.startswith("historical-address-"):
                # Exact production representation mismatch: recorded
                # friendly receiver, SDK canonical raw, retryable Inbox.
                prior_status = watcher_service.STATUS_ERROR_SYS
                prior_note = "DESTINATION_MISMATCH"
                assert (await db.execute(text(
                    "SELECT to_address FROM efhc_core.payment_intents "
                    "WHERE idempotency_key=:key AND global_id=:gid"
                ), {"key": key, "gid": gid})).scalar_one() == configured_recipient
            # Emulate a durable Watcher observation already classified
            # by the old cutoff, not a new client/wallet assertion.
            await watcher_service._ton_log_upsert(
                db, tx=tx, status=prior_status, note=prior_note,
            )
            await db.commit()
            stats = await watcher_service.reprocess_unfinished_logs(db)
            assert stats == (
                {watcher_service.STATUS_PAID_AUTO: 1}
                if expected_note is None else {}
            )
        else:
            outcome = await watcher_service.process_incoming_tx(db, tx)
            assert outcome == (
                watcher_service.STATUS_PAID_AUTO
                if expected_note is None else
                (watcher_service.STATUS_EXPIRED_NO_CREDIT
                 if case == "old" else
                 watcher_service.STATUS_ERROR_SYS
                 if expected_note == "DESTINATION_MISMATCH" else
                 watcher_service.STATUS_PENDING_MANUAL)
            )
        await db.commit()
        after = await snapshot()
        note = (await db.execute(text(
            "SELECT last_error FROM efhc_core.ton_inbox_logs "
            "WHERE tx_hash=:tx"
        ), {"tx": tx.tx_hash})).scalar_one()
        assert note == expected_note
        claim_count = (await db.execute(text(
            "SELECT count(*) FROM efhc_core.tx_hash_locks "
            "WHERE tx_hash=:tx"
        ), {"tx": tx.tx_hash})).scalar_one()
        if expected_note is None:
            assert after[0][:4] == (
                "CONFIRMED", "PAID_AUTO", tx.tx_hash, tx.tx_hash
            )
            assert after[0][4] is not None
            assert after[0][5:] == (110, 10)
            assert claim_count == 1
            credits = after[1][len(before[1]):]
            assert len(credits) == 2
            assert ("credit", gid, None, 10,
                    "shop_external_efhc_confirm") in credits
            assert ("debit", None, "BANK_EFHC", 10,
                    "mirror:shop_external_efhc_confirm") in credits
            assert await watcher_service.process_incoming_tx(db, tx) == (
                "already_final"
            )
            await db.commit()
            assert await snapshot() == after
        else:
            assert after == before
            assert claim_count == 0


async def test_shop_destination_canonical_comparison_remains_fail_closed():
    from app.lib.ton_address import to_friendly_ton_address
    from app.services.payment_reconciliation_service import _shop_destination_matches

    raw = "0:" + "ab" * 32
    friendly = to_friendly_ton_address(raw, bounceable=False)
    bounceable = to_friendly_ton_address(raw, bounceable=True)
    bad_crc = friendly[:-1] + ("A" if friendly[-1] != "A" else "B")
    assert _shop_destination_matches(raw, friendly)
    assert _shop_destination_matches(bounceable, friendly)
    assert not _shop_destination_matches(raw, bad_crc)
    assert not _shop_destination_matches(bad_crc, bad_crc)
    assert not _shop_destination_matches(raw, "-1:" + "ab" * 32)
    assert not _shop_destination_matches(raw, "")
    assert not _shop_destination_matches("", "")
    assert not _shop_destination_matches(raw, " " + raw)
    assert not _shop_destination_matches(raw, None)
