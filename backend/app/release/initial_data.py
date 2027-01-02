"""Idempotent creation of required EFHC system data."""

from __future__ import annotations

import json
import os
from decimal import Decimal
from typing import Any

from app.release.database_connection import connect

BANK_BALANCE = Decimal("5000000.00000000")
BANK_SYSTEM_ENTITY = "BANK_EFHC"

SYSTEM_MANAGED_HUB_LINKS: dict[str, dict[str, object]] = {
    "efhc_buy": {
        "title": "Shop",
        "subtitle": "External buy-flow handoff for EFHC.",
        "url": "/hub/efhc-handoff",
        "target_kind": "backend_handoff",
        "open_mode": "same_app",
        "sort_order": 10,
        "is_active": True,
        "icon_key": "efhc",
    },
    "vip_getgems": {
        "title": "EFHC VIP NFT",
        "subtitle": "Open VIP NFT collection on GetGems.",
        "url": "https://getgems.io/efhc-nft",
        "target_kind": "external_url",
        "open_mode": "external_browser",
        "sort_order": 20,
        "is_active": True,
        "icon_key": "vip",
    },
    "efhc_ceo": {
        "title": "CEO EFHC",
        "subtitle": "",
        "url": "https://t.me/EFHC_Official",
        "target_kind": "external_url",
        "open_mode": "external_browser",
        "sort_order": 30,
        "is_active": False,
        "icon_key": "link",
    },
    "efhc_admin": {
        "title": "Админ",
        "subtitle": "",
        "url": "https://t.me/EFHC_Administrator",
        "target_kind": "external_url",
        "open_mode": "external_browser",
        "sort_order": 40,
        "is_active": True,
        "icon_key": "link",
    },
}
# Ordinary start links are installed once, not protected or repaired.
# Preserve their deletion, destination and visibility on every upgrade.
INITIAL_USER_MANAGED_HUB_LINKS: dict[str, dict[str, object]] = {
    "hub_mxtvuqcl_6v6h7q": {
        "title": "EFHC DYOR",
        "subtitle": None,
        "url": (
            "https://dyor.io/token/"
            "EQDNcpWf9mXgSPDubDCzvuaX-juL4p8MuUwrQC-36sARRBuw"
        ),
        "target_kind": "external_url",
        "open_mode": "external_browser",
        "sort_order": 60,
        "is_active": True,
        "icon_key": "link",
    },
}
USER_MANAGED_HUB_LINK_CODES: frozenset[str] = frozenset(
    INITIAL_USER_MANAGED_HUB_LINKS
)


# OWNER Q1395: approved clean-install price baseline, 29.12.2026.
# OWNER 01.01.2027: the fresh catalog starts active as in TEST.
# Never reset an existing catalog or import TEST NFT-number stock.
SHOP_START_FIXED_PRICES: tuple[tuple[int, str, str, int], ...] = (
    (10, "4.41", "2.94", 2),
    (50, "21.83", "14.55", 3),
    (100, "43.65", "29.10", 3),
    (150, "65.48", "43.65", 3),
    (200, "87.30", "58.20", 3),
    (250, "109.13", "72.75", 3),
    (300, "130.95", "87.30", 3),
    (350, "152.78", "101.85", 3),
    (500, "213.75", "142.50", 5),
    (750, "320.63", "213.75", 5),
    (1000, "405.00", "270.00", 10),
    (1500, "607.50", "405.00", 10),
    (2000, "810.00", "540.00", 10),
    (2500, "1012.50", "675.00", 10),
    (3000, "1147.50", "765.00", 15),
)
SHOP_START_CUSTOM_PRICES = ("0.45", "0.30")
SHOP_START_VIP_PRICES = ("250.00", "180.00", "720.00000000")
SHOP_START_VIP_SELECTED_PRICES = ("300.00", "220.00", "880.00000000")


def seed_shop_start_prices(cur: Any) -> int:
    """Insert the 18 approved price rows on a pristine installation."""
    rows: list[tuple[
        str, str, Decimal | None, str, str, str, int,
        dict[str, object],
    ]] = []
    for qty, gram, usdt, discount in SHOP_START_FIXED_PRICES:
        rows.append((
            f"EFHC_PACKAGE_{qty}", f"{qty} EFHCm", Decimal(qty),
            "EFHC_PACKAGE", "efhc", "bank_credit", qty,
            {
                "price_ton": gram,
                "price_usdt": usdt,
                "discount_percent_ton": discount,
                "discount_percent_usdt": discount,
                "quantity_efhc": f"{qty}.00000000",
            },
        ))
    rows.append((
        "EFHC_PACKAGE_CUSTOM", "Свободный выбор EFHCm", None,
        "EFHC_PACKAGE", "efhc", "bank_credit", 1500,
        {
            "price_ton": SHOP_START_CUSTOM_PRICES[0],
            "price_usdt": SHOP_START_CUSTOM_PRICES[1],
        },
    ))
    for sku, title, kind, order, values in (
        ("EFHC_VIP_NFT_ANY", "EFHC VIP NFT", "NFT_VIP", 2000,
         SHOP_START_VIP_PRICES),
        (
            "EFHC_VIP_NFT_ANY_SELECTED_PRICE",
            "EFHC VIP NFT · выбор номера",
            "NFT_VIP_SELECTED_PRICE", 2001,
            SHOP_START_VIP_SELECTED_PRICES,
        ),
    ):
        price_values: dict[str, object] = dict(zip(
            ("price_ton", "price_usdt", "price_efhc"),
            values, strict=True,
        ))
        if kind == "NFT_VIP":
            price_values["reference_price_efhc"] = "800.00000000"
        rows.append((
            sku, title, None, kind,
            "vip" if kind == "NFT_VIP" else "vip_price",
            "manual", order, price_values,
        ))
    inserted = 0
    for row in rows:
        sku, title, qty, kind, category, delivery, order, values = row
        extra = {
            "item_type": kind,
            "status": "live",
            "category": category,
            "badge": "",
            "action_mode": "checkout",
            "delivery_mode": delivery,
            "pay_currencies": (
                ["TON", "USDT"] if kind == "EFHC_PACKAGE"
                else ["TON", "USDT", "EFHC"]
            ),
            "sort_order": order,
            **values,
        }
        cur.execute(
            "INSERT INTO efhc_core.shop_items "
            "(sku, title, quantity_efhc, is_active, extra, "
            "created_at, updated_at) "
            "VALUES (%s, %s, %s, TRUE, CAST(%s AS jsonb), "
            "NOW(), NOW()) ON CONFLICT (sku) DO NOTHING RETURNING sku",
            (sku, title, qty, json.dumps(extra, ensure_ascii=False)),
        )
        inserted += int(cur.fetchone() is not None)
    return inserted


def initial_bank_balance() -> Decimal:
    (
        'Validate the canonical clean-install amount, never the live '
        'balance.'
    )
    raw_balance = os.environ.get("BANK_INITIAL_BALANCE_EFHC")
    if raw_balance != str(BANK_BALANCE):
        raise RuntimeError(
            
                'BANK_INITIAL_BALANCE_EFHC must equal the canonical D8 '
                'initial capitalization'
            
        )
    return Decimal(raw_balance)


def _insert_hub_link(
    cur: Any, code: str, row: dict[str, object],
) -> bool:
    cur.execute(
        "INSERT INTO efhc_core.hub_links "
        "(code, title, subtitle, url, target_kind, open_mode, "
        "is_active, sort_order, icon_key) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (code) DO NOTHING RETURNING code",
        (
            code, row["title"], row["subtitle"], row["url"],
            row["target_kind"], row["open_mode"], row["is_active"],
            row["sort_order"], row["icon_key"],
        ),
    )
    return cur.fetchone() is not None


def _present_protected_hub_links(cur: Any) -> set[str]:
    cur.execute(
        "SELECT code FROM efhc_core.hub_links WHERE code = ANY(%s)",
        (list(SYSTEM_MANAGED_HUB_LINKS),),
    )
    return {str(row[0]) for row in cur.fetchall()}


def _require_protected_hub_links(cur: Any) -> None:
    missing = (
        set(SYSTEM_MANAGED_HUB_LINKS) - _present_protected_hub_links(cur)
    )
    if missing:
        raise RuntimeError(
            "Missing protected HUB links: " + ", ".join(sorted(missing))
        )


def reconcile_protected_hub_links() -> dict[str, object]:
    """Signed update/import only: repair absent protected identities.

    Do not run initial capitalization, settings/templates, catalog or
    ordinary-link seeding. Existing rows are read, never updated; no
    INSERT is attempted for existing codes (also preserves sequences).
    Verify the complete protected set in the same transaction.
    """
    with connect() as conn, conn.cursor() as cur:
        present = _present_protected_hub_links(cur)
        restored = sum(
            _insert_hub_link(cur, code, row)
            for code, row in SYSTEM_MANAGED_HUB_LINKS.items()
            if code not in present
        )
        _require_protected_hub_links(cur)
        conn.commit()
    return {"status": "ok", "protected_hub_links_restored": restored}


def seed_initial_data() -> dict[str, object]:
    """Create protected rows and ordinary defaults on first install."""
    initial_balance = initial_bank_balance()
    scheduler_defaults = {
        "scheduler.enabled": "true",
        "scheduler.ton_reconcile_tick_counter": "0",
        "scheduler.ton_reconcile_last_success_at": "",
        "ranks.last_snapshot_at": "",
        "ranks.total_users": "0",
        "ranks.last_daily_claim_date": "",
    }
    templates = {
        "task_reject_fallback": (
            "Выполнение не подтверждено.",
            "Автоответ при отклонении задания",
        ),
        "task_approve_fallback": (
            None,
            "Автоответ при одобрении задания",
        ),
    }
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO efhc_core.bank_balance "
            "(key, balance) VALUES (%s, %s) "
            "ON CONFLICT (key) DO NOTHING RETURNING key",
            ("EFHC_MAIN", initial_balance),
        )
        # Initial capitalization is created in the same transaction.
        # A repaired/corrupt bank row alone is not a clean installation.
        bank_created = cur.fetchone() is not None
        fresh_install = False
        if bank_created:
            cur.execute(
                "SELECT NOT EXISTS (SELECT 1 FROM efhc_core.hub_links) "
                "AND NOT EXISTS (SELECT 1 FROM efhc_core.app_settings) "
                "AND NOT EXISTS "
                "(SELECT 1 FROM efhc_core.system_templates) "
                "AND NOT EXISTS (SELECT 1 FROM efhc_core.users) "
                "AND NOT EXISTS (SELECT 1 FROM efhc_core.shop_items) "
                "AND NOT EXISTS (SELECT 1 FROM efhc_core.shop_orders)"
            )
            fresh_install = bool(cur.fetchone()[0])
        links = dict(SYSTEM_MANAGED_HUB_LINKS)
        if fresh_install:
            links.update(INITIAL_USER_MANAGED_HUB_LINKS)
        for key, value in scheduler_defaults.items():
            cur.execute(
                "INSERT INTO efhc_core.app_settings "
                "(key, value) VALUES (%s, %s) "
                "ON CONFLICT (key) DO NOTHING",
                (key, value),
            )
        for key, (content, description) in templates.items():
            cur.execute(
                "INSERT INTO efhc_core.system_templates "
                "(key, content, description) "
                "VALUES (%s, %s, %s) "
                "ON CONFLICT (key) DO NOTHING",
                (key, content, description),
            )
        for code, row in links.items():
            _insert_hub_link(cur, code, row)
        shop_prices_inserted = (
            seed_shop_start_prices(cur) if fresh_install else 0
        )
        conn.commit()

    return {
        "bank_efhc": BANK_SYSTEM_ENTITY,
        "settings": len(scheduler_defaults),
        "templates": len(templates),
        "hub_links": len(links),
        "shop_start_prices_inserted": shop_prices_inserted,
        "status": "ok",
    }


def validate_initial_data() -> dict[str, object]:
    """Ensure required rows exist after idempotent seeding."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM efhc_core.bank_balance "
            "WHERE key = 'EFHC_MAIN'"
        )
        if int(cur.fetchone()[0]) != 1:
            raise RuntimeError("EFHC_MAIN bank balance is missing")
        _require_protected_hub_links(cur)
    return {"status": "ok", "bank_efhc": BANK_SYSTEM_ENTITY}
