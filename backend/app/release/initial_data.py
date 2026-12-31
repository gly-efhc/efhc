"""Idempotent creation of required EFHC system data."""

from __future__ import annotations

import os
from decimal import Decimal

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
# Every code not listed above is user-managed.
# Seed never changes it.
USER_MANAGED_HUB_LINK_CODES: frozenset[str] = frozenset()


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


def seed_initial_data() -> dict[str, object]:
    """Insert only missing system rows; never reset user data."""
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
            "ON CONFLICT (key) DO NOTHING",
            ("EFHC_MAIN", initial_balance),
        )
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
        for code, row in SYSTEM_MANAGED_HUB_LINKS.items():
            cur.execute(
                "INSERT INTO efhc_core.hub_links "
                "(code, title, subtitle, url, target_kind, open_mode, "
                "is_active, sort_order, icon_key) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (code) DO NOTHING",
                (
                    code,
                    row["title"],
                    row["subtitle"],
                    row["url"],
                    row["target_kind"],
                    row["open_mode"],
                    row["is_active"],
                    row["sort_order"],
                    row["icon_key"],
                ),
            )
        conn.commit()

    return {
        "bank_efhc": BANK_SYSTEM_ENTITY,
        "settings": len(scheduler_defaults),
        "templates": len(templates),
        "hub_links": len(SYSTEM_MANAGED_HUB_LINKS),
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
        cur.execute(
            "SELECT code FROM efhc_core.hub_links WHERE code = ANY(%s)",
            (list(SYSTEM_MANAGED_HUB_LINKS),),
        )
        present = {str(row[0]) for row in cur.fetchall()}
        missing = set(SYSTEM_MANAGED_HUB_LINKS) - present
        if missing:
            raise RuntimeError(
                "Missing protected HUB links: "
                + ", ".join(sorted(missing))
            )
    return {"status": "ok", "bank_efhc": BANK_SYSTEM_ENTITY}
