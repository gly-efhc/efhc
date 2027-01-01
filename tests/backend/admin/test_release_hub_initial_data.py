"""Release HUB seed lifecycle, using isolated SQL storage."""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

from app.release import initial_data
from app.services.hub_reserved_links import is_reserved


class SeedConnection:
    """Use SQLite's matching INSERT/RETURNING conflict semantics."""

    def __init__(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.execute("ATTACH DATABASE ':memory:' AS efhc_core")
        self.db.executescript(
            """
            CREATE TABLE efhc_core.bank_balance (
                key TEXT PRIMARY KEY, balance TEXT
            );
            CREATE TABLE efhc_core.app_settings (
                key TEXT PRIMARY KEY, value TEXT
            );
            CREATE TABLE efhc_core.system_templates (
                key TEXT PRIMARY KEY, content TEXT, description TEXT
            );
            CREATE TABLE efhc_core.hub_links (
                code TEXT PRIMARY KEY, title TEXT, subtitle TEXT,
                url TEXT, target_kind TEXT, open_mode TEXT,
                is_active INTEGER, sort_order INTEGER, icon_key TEXT
            );
            CREATE TABLE efhc_core.users (global_id INTEGER);
            CREATE TABLE efhc_core.shop_items (
                sku TEXT PRIMARY KEY, title TEXT, quantity_efhc TEXT,
                is_active INTEGER, extra TEXT, created_at TEXT,
                updated_at TEXT
            );
            CREATE TABLE efhc_core.shop_orders (id INTEGER);
            """
        )
        self.result = self.db.cursor()

    @contextmanager
    def cursor(self):
        yield self

    @contextmanager
    def connect(self):
        with self.db:
            yield self

    def execute(self, sql, params=()):
        if "code = ANY(%s)" in sql:
            params = tuple(params[0])
            slots = ", ".join("?" for _ in params)
            sql = sql.replace("code = ANY(%s)", f"code IN ({slots})")
        params = tuple(
            str(v) if isinstance(v, Decimal) else v
            for v in params
        )
        sql = sql.replace("CAST(%s AS jsonb)", "%s")
        sql = sql.replace("NOW()", "CURRENT_TIMESTAMP")
        self.result.execute(sql.replace("%s", "?"), params)

    def fetchone(self):
        return self.result.fetchone()

    def fetchall(self):
        return self.result.fetchall()

    def commit(self):
        self.db.commit()

    def shop(self):
        rows = self.db.execute(
            "SELECT sku, is_active, extra FROM efhc_core.shop_items"
        )
        return {
            sku: (active, json.loads(extra))
            for sku, active, extra in rows
        }

    def links(self):
        rows = self.db.execute(
            "SELECT code, title, subtitle, url, target_kind, "
            "open_mode, is_active, sort_order, icon_key "
            "FROM efhc_core.hub_links"
        )
        return {row[0]: row[1:] for row in rows}


class ReleaseHubInitialDataTest(unittest.TestCase):
    def setUp(self):
        self.conn = SeedConnection()
        self.addCleanup(self.conn.db.close)
        env = patch.dict(
            "os.environ",
            {"BANK_INITIAL_BALANCE_EFHC": "5000000.00000000"},
        )
        env.start()
        self.addCleanup(env.stop)
        connection = patch.object(
            initial_data, "connect", self.conn.connect
        )
        connection.start()
        self.addCleanup(connection.stop)

    def test_fresh_install_has_exact_five_links(self):
        result = initial_data.seed_initial_data()
        self.assertEqual(result["hub_links"], 5)
        links = self.conn.links()
        self.assertEqual(len(links), 5)
        self.assertEqual(
            {code for code in links if is_reserved(code)},
            {"efhc_buy", "vip_getgems", "efhc_ceo", "efhc_admin"},
        )
        self.assertEqual(
            {code for code, row in links.items() if not row[5]},
            {"efhc_ceo"},
        )
        self.assertEqual(
            links["hub_mxtvuqcl_6v6h7q"],
            (
                "EFHC DYOR", None,
                "https://dyor.io/token/"
                "EQDNcpWf9mXgSPDubDCzvuaX-juL4p8MuUwrQC-36sARRBuw",
                "external_url", "external_browser", 1, 60, "link",
            ),
        )
        initial_data.validate_initial_data()
        result = initial_data.seed_initial_data()
        self.assertEqual(result["hub_links"], 4)
        self.assertEqual(self.conn.links(), links)

    def test_upgrade_preserves_mutations_and_ordinary_deletion(self):
        initial_data.seed_initial_data()
        self.conn.db.execute(
            "UPDATE efhc_core.hub_links "
            "SET url = 'https://example.org', is_active = 1 "
            "WHERE code = 'efhc_ceo'"
        )
        self.conn.db.execute(
            "UPDATE efhc_core.hub_links SET is_active = 0 "
            "WHERE code = 'vip_getgems'"
        )
        self.conn.db.execute(
            "DELETE FROM efhc_core.hub_links WHERE code = "
            "'hub_mxtvuqcl_6v6h7q'"
        )
        self.conn.db.execute(
            "DELETE FROM efhc_core.hub_links WHERE code = 'efhc_admin'"
        )
        self.conn.db.commit()
        before = self.conn.links()
        initial_data.seed_initial_data()
        after = self.conn.links()
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertEqual(set(after) - set(before), {"efhc_admin"})
        self.assertEqual(after["efhc_admin"][5], 1)
        initial_data.validate_initial_data()

    def test_existing_ordinary_edit_is_preserved(self):
        initial_data.seed_initial_data()
        self.conn.db.execute(
            "UPDATE efhc_core.hub_links "
            "SET url = 'https://example.org', is_active = 0 "
            "WHERE code = 'hub_mxtvuqcl_6v6h7q'"
        )
        self.conn.db.commit()
        before = self.conn.links()
        initial_data.seed_initial_data()
        self.assertEqual(self.conn.links(), before)

    def test_missing_bank_repair_is_not_fresh_install(self):
        self.conn.db.execute(
            "INSERT INTO efhc_core.app_settings "
            "VALUES ('existing-setting', 'preserve')"
        )
        self.conn.db.commit()
        initial_data.seed_initial_data()
        self.assertEqual(
            set(self.conn.links()),
            set(initial_data.SYSTEM_MANAGED_HUB_LINKS)
        )

    def test_fresh_catalog_matches_approved_prices(self):
        result = initial_data.seed_initial_data()
        self.assertEqual(result["shop_start_prices_inserted"], 18)
        rows = self.conn.shop()
        self.assertEqual(len(rows), 18)
        for active, data in rows.values():
            self.assertTrue(active)
            self.assertEqual(data["status"], "live")
            self.assertNotEqual(data["item_type"], "NFT_VIP_NUMBER")
        for qty, ton, usdt, discount in (
            initial_data.SHOP_START_FIXED_PRICES
        ):
            data = rows[f"EFHC_PACKAGE_{qty}"][1]
            self.assertEqual(data["price_ton"], ton)
            self.assertEqual(data["price_usdt"], usdt)
            self.assertEqual(data["discount_percent_ton"], discount)
            self.assertEqual(data["discount_percent_usdt"], discount)
            self.assertEqual(data["pay_currencies"], ["TON", "USDT"])
            for value, rate in ((ton, "0.45"), (usdt, "0.30")):
                ordinary = Decimal(rate) * qty
                final = ordinary * Decimal(100 - discount) / 100
                self.assertEqual(
                    Decimal(value), final.quantize(
                        Decimal("0.01"), rounding="ROUND_CEILING"
                    ),
                )
        custom = rows["EFHC_PACKAGE_CUSTOM"][1]
        self.assertEqual(
            (custom["price_ton"], custom["price_usdt"]),
            ("0.45", "0.30"),
        )
        vip = rows["EFHC_VIP_NFT_ANY"][1]
        self.assertEqual(
            tuple(vip[k] for k in (
                "price_ton", "price_usdt", "price_efhc",
                "reference_price_efhc",
            )),
            ("250.00", "180.00", "720.00000000", "800.00000000"),
        )
        tier = rows["EFHC_VIP_NFT_ANY_SELECTED_PRICE"][1]
        self.assertEqual(
            tuple(tier[k] for k in (
                "price_ton", "price_usdt", "price_efhc",
            )),
            ("300.00", "220.00", "880.00000000"),
        )

    def test_upgrade_never_resets_existing_catalog(self):
        initial_data.seed_initial_data()
        self.conn.db.execute(
            "UPDATE efhc_core.shop_items SET is_active = 0, extra = ? "
            "WHERE sku = 'EFHC_PACKAGE_10'",
            (json.dumps({"status": "hidden", "price_ton": "0.00"}),),
        )
        self.conn.db.execute(
            "DELETE FROM efhc_core.shop_items "
            "WHERE sku = 'EFHC_PACKAGE_CUSTOM'"
        )
        self.conn.db.commit()
        before = self.conn.shop()
        result = initial_data.seed_initial_data()
        self.assertEqual(result["shop_start_prices_inserted"], 0)
        self.assertEqual(self.conn.shop(), before)

    def test_existing_shop_alone_blocks_fresh_catalog(self):
        self.conn.db.execute(
            "INSERT INTO efhc_core.shop_items (sku, is_active, extra) "
            "VALUES ('EFHC_10', 0, ?)",
            (json.dumps({"status": "hidden", "price_ton": "0"}),),
        )
        self.conn.db.commit()
        before = self.conn.shop()
        result = initial_data.seed_initial_data()
        self.assertEqual(result["shop_start_prices_inserted"], 0)
        self.assertEqual(self.conn.shop(), before)
