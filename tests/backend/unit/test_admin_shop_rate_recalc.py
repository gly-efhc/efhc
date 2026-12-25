import asyncio
import copy
import json
from decimal import Decimal
from types import SimpleNamespace

from app.services import shop_service as shop


def test_fixed_shop_rate_recalculation_is_atomic_and_currency_scoped(monkeypatch):
    async def run():
        custom = shop.CUSTOM_EFHC_PACKAGE_SKU
        fixed = shop.CANONICAL_FIXED_PACKAGE_SKUS
        codes = sorted([custom, *fixed])
        rows = {
            code: {
                "sku": code, "is_active": code != "EFHC_PACKAGE_50",
                "extra": {"item_type": shop.ITEM_TYPE_EFHC_PACKAGE,
                          "status": "hidden" if code == "EFHC_PACKAGE_50" else "live",
                          "price_ton": "0.10", "price_usdt": "7.00",
                          "pay_currencies": ["TON", "USDT"], "marker": code},
            }
            for code in codes
        }
        rows[custom]["extra"].update(price_ton="0.35", price_usdt="0.30")
        rows[shop.CANONICAL_VIP_SKU] = {
            "sku": shop.CANONICAL_VIP_SKU, "is_active": True,
            "extra": {"price_ton": "99.99", "price_usdt": "99.99"},
        }
        original = copy.deepcopy(rows)
        pending = copy.deepcopy(rows)
        events = []
        committed_events = []
        fail_after = None

        async def commit():
            rows.update(copy.deepcopy(pending))
            committed_events.extend(events)
            events.clear()

        async def rollback():
            pending.clear()
            pending.update(copy.deepcopy(rows))
            events.clear()

        db = SimpleNamespace(commit=commit, rollback=rollback)

        async def read_canonical(_db, *, skus, for_update):
            assert sorted(skus) == list(skus)
            assert set(skus) <= set(codes)
            assert for_update
            return SimpleNamespace(mappings=lambda: SimpleNamespace(
                all=lambda: [pending[code] for code in skus if code in pending],
            ))

        async def get_row(_db, *, code, for_update=False):
            return pending.get(code)

        async def write(_db, params):
            if fail_after is not None and len(events) >= fail_after:
                raise RuntimeError("simulated persistence failure")
            row = pending[params["code"]]
            row["is_active"] = params["active"]
            row["extra"] = json.loads(params["extra"])

        async def history(_db, *, code, action, detail, before, after):
            assert action == "price"
            assert before["sku"] == after["sku"] == code
            events.append(code)

        monkeypatch.setattr(shop.crud, "read_canonical_items", read_canonical)
        monkeypatch.setattr(shop.crud, "write_item_price", write)
        monkeypatch.setattr(shop, "_admin_get_item_row", get_row)
        monkeypatch.setattr(shop, "_admin_append_item_history", history)

        # A manual promotion below the 20% cap is raised to the minimum.
        await shop.admin_set_price(
            db, code="EFHC_PACKAGE_50", price_ton=Decimal("0.50"),
        )
        assert rows["EFHC_PACKAGE_50"]["extra"]["price_ton"] == "14.00"
        assert not rows["EFHC_PACKAGE_50"]["is_active"]
        assert rows["EFHC_PACKAGE_50"]["extra"]["price_usdt"] == "7.00"
        # A new rate raises existing low prices, but not an unrelated currency.
        await shop.admin_set_price(db, code=custom, price_ton=Decimal("0.40"))
        assert rows[custom]["extra"]["price_ton"] == "0.40"
        assert rows["EFHC_PACKAGE_10"]["extra"]["price_ton"] == "3.20"
        assert rows["EFHC_PACKAGE_50"]["extra"]["price_ton"] == "16.00"
        assert rows["EFHC_PACKAGE_50"]["extra"]["price_usdt"] == "7.00"
        assert rows[shop.CANONICAL_VIP_SKU] == original[shop.CANONICAL_VIP_SKU]
        assert shop._discount_limited_price(
            Decimal("0.01"), Decimal("3.51"), shop.PAY_TON,
        ) == Decimal("2.81")
        assert shop._discount_limited_price(
            Decimal("0.00000001"), Decimal("1.00000001"), shop.PAY_EFHC,
        ) == Decimal("0.80000001")
        assert shop._discount_limited_price(
            Decimal("0.00"), Decimal("3.51"), shop.PAY_TON,
        ) == Decimal("0.00")
        # Existing price rows are limited on read without changing old orders
        # or touching the database; the same helper feeds fresh checkout quotes.
        vip = shop.ShopItemDTO(
            id=1, code=shop.CANONICAL_VIP_SKU, title="VIP NFT",
            item_type=shop.ITEM_TYPE_NFT_VIP, is_active=True,
            price_ton=Decimal("1.00"), price_usdt=Decimal("0.00"),
            price_efhc=Decimal("0.10000000"),
            pay_currencies=["TON", "EFHC"],
            extra_json={"reference_price_ton": "10.00",
                        "reference_price_usdt": "10.00",
                        "reference_price_efhc": "1.00000001"},
        )
        limited = shop._cap_catalog_item(vip, {})
        assert limited.price_ton == Decimal("8.00")
        assert limited.price_usdt == Decimal("0.00")
        assert limited.price_efhc == Decimal("0.80000001")
        assert vip.price_ton == Decimal("1.00")
        assert limited.pay_currencies == vip.pay_currencies
        # Reset only the isolated fixture before the original bulk scenarios.
        rows.clear()
        rows.update(copy.deepcopy(original))
        pending.clear()
        pending.update(copy.deepcopy(original))
        committed_events.clear()
        result = await shop.admin_set_price(db, code="RECALCULATE_FIXED_GRAM")
        assert result["updated"] == 15
        for code, nominal in fixed.items():
            assert rows[code]["extra"]["price_ton"] == str(Decimal("0.35") * nominal)
            assert rows[code]["extra"]["price_usdt"] == "7.00"
            assert rows[code]["is_active"] == original[code]["is_active"]
            assert rows[code]["extra"]["status"] == original[code]["extra"]["status"]
            assert rows[code]["extra"]["marker"] == code
        assert rows[custom] == original[custom]
        assert rows[shop.CANONICAL_VIP_SKU] == original[shop.CANONICAL_VIP_SKU]
        assert set(committed_events) == set(fixed)
        baseline = copy.deepcopy(rows)
        fail_after = 3
        try:
            await shop.admin_set_price(db, code="RECALCULATE_FIXED_USDT")
        except RuntimeError as exc:
            assert str(exc) == "simulated persistence failure"
        else:
            raise AssertionError("expected write failure")
        assert rows == baseline == pending
        assert not events
        fail_after = None
        result = await shop.admin_set_price(db, code="RECALCULATE_FIXED_USDT")
        assert result["updated"] == 15
        for code, nominal in fixed.items():
            assert rows[code]["extra"]["price_usdt"] == str(Decimal("0.30") * nominal)
            assert rows[code]["extra"]["price_ton"] == baseline[code]["extra"]["price_ton"]
        rows[custom]["extra"]["price_ton"] = "0.00"
        pending[custom]["extra"]["price_ton"] = "0.00"
        baseline = copy.deepcopy(rows)
        try:
            await shop.admin_set_price(db, code="RECALCULATE_FIXED_GRAM")
        except ValueError:
            pass
        else:
            raise AssertionError("zero rate must be rejected")
        assert rows == baseline == pending

    asyncio.run(run())
