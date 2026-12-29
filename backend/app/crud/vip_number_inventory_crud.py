(
    'Derived custody stock for VIP sale; ownership truth stays in the '
    'collection registry.'
)

from __future__ import annotations

import base64
import hashlib
import json
import re
from dataclasses import dataclass

from app.core.config_core import get_settings
from app.lib.ton_address import parse_ton_address
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

PREFIX = "shop.vip_nft.occupied."  # Preserve the existing per-number lock namespace.
STOCK_KEY = "shop.vip_nft.custody_stock"
AVAILABLE_KEY = STOCK_KEY + ".available"
OCCUPIED_KEY = STOCK_KEY + ".occupied"
BITSET_BYTES = (
    1250  # 10,000 bits; base64 is 1668 chars, within varchar(2048).
)
OBSERVATION_KEY = "scheduler.vip_collection.observation"
CUSTODY_WALLET = (
    "0:4795616959ff5c3eac1dae7db7cc56ee55eec34c3ac90ba52f8086a40d79a0e0"
)
# OWNER Q1417: canonical Admin NFT #0113 is protected stock, even when
# NFT-based Admin authentication is disabled. This never grants Admin
# access.
RESERVED_ADMIN_NFT_ITEM = (
    "EQDvvZCMEs5WIOrdO4r-F9NmsyEU5HyVN0uo1yfAqLG3qyLj"
)
_NUMBER = re.compile(r"(?!0000)[0-9]{4}")


@dataclass(frozen=True)
class VipNumberStock:
    fresh: bool
    available: set[str]
    occupied: set[str]


def admin_nft_addresses() -> set[str]:
    (
        'Sale-only protected NFT item identities; never an RBAC '
        'authorization.'
    )
    configured = {
        parse_ton_address(str(value).strip()).raw
        for value in (
            getattr(get_settings(), "TON_ADMIN_NFT_IDS", []) or []
        )
        if str(value).strip()
    }
    return configured | {parse_ton_address(RESERVED_ADMIN_NFT_ITEM).raw}


async def lock_number(db: AsyncSession, number: str) -> None:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": PREFIX + number},
    )


def _address_fingerprint(addresses: set[str]) -> str:
    payload = json.dumps(
        sorted(addresses), separators=(",", ":")
    ).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def _encode_numbers(numbers: set[str]) -> str:
    bits = bytearray(BITSET_BYTES)
    for number in numbers:
        if _NUMBER.fullmatch(number) is None:
            raise ValueError("Invalid VIP stock number")
        index = int(number)
        bits[index // 8] |= 1 << (index % 8)
    return base64.b64encode(bits).decode("ascii")


def _decode_numbers(value: str) -> set[str]:
    bits = base64.b64decode(value, validate=True)
    if len(bits) != BITSET_BYTES or bits[0] & 1:
        raise ValueError("Invalid VIP stock bitset")
    numbers: set[str] = set()
    for offset, byte in enumerate(bits):
        while byte:
            low = byte & -byte
            numbers.add(f"{offset * 8 + low.bit_length() - 1:04d}")
            byte ^= low
    return numbers


def _bitset_digest(available: str, occupied: str) -> str:
    return hashlib.sha256(
        (available + ":" + occupied).encode("ascii")
    ).hexdigest()


async def read_stock(db: AsyncSession) -> VipNumberStock:
    (
        'One read, fail closed if the exact observation or Admin set '
        'changed.'
    )
    result = await db.execute(
        text(
            '\n        SELECT stock.value AS stock_value, '
            'observation.value AS observation_value,\n               '
            'available.value AS available_value, occupied.value AS '
            'occupied_value,\n               extract(epoch FROM (now() '
            '- observation.updated_at)) AS age_seconds\n          FROM '
            'efhc_core.app_settings stock\n          JOIN '
            'efhc_core.app_settings observation ON observation.key = '
            ':observation_key\n          JOIN efhc_core.app_settings '
            'available ON available.key = :available_key\n          '
            'JOIN efhc_core.app_settings occupied ON occupied.key = '
            ':occupied_key\n         WHERE stock.key = :stock_key\n    '
        ),
        {
            "stock_key": STOCK_KEY,
            "observation_key": OBSERVATION_KEY,
            "available_key": AVAILABLE_KEY,
            "occupied_key": OCCUPIED_KEY,
        },
    )
    row = result.mappings().first()
    empty = VipNumberStock(False, set(), set())
    if row is None:
        return empty
    try:
        manifest = json.loads(row["stock_value"])
        available_value, occupied_value = (
            row["available_value"],
            row["occupied_value"],
        )
        if (
            not isinstance(manifest, dict)
            or manifest.get("observation") != row["observation_value"]
            or manifest.get("admin_sha256")
            != _address_fingerprint(admin_nft_addresses())
            or manifest.get("bitsets_sha256")
            != _bitset_digest(available_value, occupied_value)
            or not 0
            <= float(row["age_seconds"])
            <= int(
                getattr(get_settings(), "NFT_CACHE_TTL_SECONDS", 900)
                or 900
            )
        ):
            return empty
        available = _decode_numbers(available_value)
        occupied = _decode_numbers(occupied_value)
        if available & occupied:
            return empty
        return VipNumberStock(True, available, occupied)
    except (KeyError, TypeError, ValueError):
        return empty


async def read_occupied(db: AsyncSession) -> set[str]:
    (
        'Externally owned or protected minted numbers, not unminted '
        'numbers.'
    )
    return (await read_stock(db)).occupied


async def publish_stock(
    db: AsyncSession,
    *,
    observation: str,
    stock: dict[str, str],
    occupied: set[str],
) -> int:
    (
        'Materialize new verified custody rows without changing '
        'existing rows.\n\n    Caller holds the collection observation '
        'lock, so the complete metadata\n    evidence and its '
        'observation cursor cannot diverge during publication.\n    '
        'The number advisory locks serialize first insertion with '
        'manual writes.\n    '
    )
    if (
        any(
            _NUMBER.fullmatch(number) is None
            for number in [*stock, *occupied]
        )
        or set(stock) & occupied
    ):
        raise ValueError("Invalid VIP stock numbers")
    numbers = sorted(stock)
    new_rows = 0
    if numbers:
        missing = await db.execute(
            text(
                '\n            SELECT number FROM unnest(CAST(:numbers '
                'AS text[])) AS n(number)\n             WHERE NOT '
                'EXISTS (\n                SELECT 1 FROM '
                'efhc_core.shop_items item\n                 WHERE '
                "item.sku IN ('EFHC_VIP_NFT_ANY_NUMBER_' || n.number,\n"
                '                                    '
                "'EFHC_VIP_NFT_NUMBER_' || n.number)\n             )\n "
                '            ORDER BY number\n        '
            ),
            {"numbers": numbers},
        )
        missing_numbers = list(missing.scalars())
        for number in missing_numbers:
            await lock_number(db, number)
        if missing_numbers:
            inserted = await db.execute(
                text(
                    '\n                WITH parent AS (\n              '
                    '      SELECT sku FROM efhc_core.shop_items\n      '
                    "               WHERE sku IN ('EFHC_VIP_NFT_ANY', "
                    "'EFHC_VIP_NFT')\n                       AND "
                    "extra->>'item_type' = 'NFT_VIP'\n                 "
                    "    ORDER BY (sku = 'EFHC_VIP_NFT_ANY') DESC\n    "
                    '                 LIMIT 1\n                )\n     '
                    '           INSERT INTO efhc_core.shop_items\n     '
                    '               (sku, title, description, '
                    'quantity_efhc, is_active, extra,\n                '
                    '     created_at, updated_at)\n                '
                    "SELECT parent.sku || '_NUMBER_' || n.number,\n    "
                    "                   'EFHC VIP NFT #' || n.number,\n"
                    "                       'Четырёхзначный номер EFHC "
                    "VIP NFT.', NULL, TRUE,\n                       "
                    "jsonb_build_object('item_type', "
                    "'NFT_VIP_NUMBER',\n                           "
                    "'status', 'live', 'category', 'vip_number',\n     "
                    "                      'badge', n.number, "
                    "'action_mode', 'checkout',\n                      "
                    "     'delivery_mode', 'manual', 'pay_currencies', "
                    "'[]'::jsonb,\n                           "
                    "'sort_order', 2100 + CAST(n.number AS integer)),\n"
                    '                       now(), now()\n             '
                    '     FROM parent CROSS JOIN unnest(CAST(:numbers '
                    'AS text[])) AS n(number)\n                 WHERE '
                    'NOT EXISTS (\n                    SELECT 1 FROM '
                    'efhc_core.shop_items item\n                     '
                    "WHERE item.sku IN ('EFHC_VIP_NFT_ANY_NUMBER_' || "
                    'n.number,\n                                       '
                    " 'EFHC_VIP_NFT_NUMBER_' || n.number)\n            "
                    '     )\n                ON CONFLICT (sku) DO '
                    'NOTHING RETURNING sku\n            '
                ),
                {"numbers": missing_numbers},
            )
            new_rows = len(inserted.fetchall())
    # Two fixed-size bitsets and one hash-bound manifest; no new DDL,
    # no repeated writes to unchanged bits, no persisted owner identity.
    admin = admin_nft_addresses()
    if any(
        parse_ton_address(address).raw in admin
        for address in stock.values()
    ):
        raise ValueError("Admin NFT cannot enter VIP stock")
    available_bits = _encode_numbers(set(stock))
    occupied_bits = _encode_numbers(occupied)
    await db.execute(
        text(
            '\n        INSERT INTO efhc_core.app_settings (key, '
            'value)\n        VALUES (:available_key, '
            ':available_value), (:occupied_key, :occupied_value)\n     '
            '   ON CONFLICT (key) DO UPDATE SET value = '
            'EXCLUDED.value, updated_at = now()\n          WHERE '
            'app_settings.value IS DISTINCT FROM EXCLUDED.value\n    '
        ),
        {
            "available_key": AVAILABLE_KEY,
            "available_value": available_bits,
            "occupied_key": OCCUPIED_KEY,
            "occupied_value": occupied_bits,
        },
    )
    await db.execute(
        text(
            '\n        INSERT INTO efhc_core.app_settings (key, '
            'value)\n        VALUES (:key, :value)\n        ON '
            'CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, '
            'updated_at = now()\n    '
        ),
        {
            "key": STOCK_KEY,
            "value": json.dumps(
                {
                    "observation": observation,
                    "admin_sha256": _address_fingerprint(admin),
                    "bitsets_sha256": _bitset_digest(
                        available_bits, occupied_bits
                    ),
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
        },
    )
    return new_rows
