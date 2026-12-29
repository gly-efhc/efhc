(
    'TON Center collection-scoped read-only provider, no per-user '
    'requests.'
)

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.domain.finance.ton_assets import (
    EFHC_VIP_NFT_COLLECTION_ADDRESS,
)
from app.integrations.ton_sdk_transport import open_toncenter_reader
from app.lib.ton_address import canonicalize_ton_address

COLLECTION = canonicalize_ton_address(EFHC_VIP_NFT_COLLECTION_ADDRESS)
PAGE_SIZE = 1000
MAX_PAGES = 32


def _uint(value: Any, bits: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("invalid unsigned value")
    if not str(value).isascii() or not str(value).isdigit():
        raise ValueError("invalid unsigned value")
    result = int(value)
    if not 0 <= result < 2**bits:
        raise ValueError("unsigned value out of range")
    return result


def _hash(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("missing transaction hash")
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("invalid transaction hash") from exc
    if len(data) != 32:
        raise ValueError("invalid transaction hash length")
    return data.hex()


@dataclass(frozen=True)
class SnapshotItem:
    nft_address: str
    nft_index: int
    wallet_address: str
    reported_real_owner: str | None
    on_sale: bool
    tx_lt: int
    number: str | None = None
    number_status: str = "missing"


@dataclass(frozen=True)
class Transfer:
    nft_address: str
    old_wallet_address: str
    wallet_address: str
    tx_lt: int
    tx_hash: str
    effective_at: datetime


def _explicit_number(attributes: Any) -> tuple[str | None, str]:
    if attributes is None:
        return None, "missing"
    if not isinstance(attributes, list):
        return None, "invalid"
    numbers = [
        attr.get("value")
        for attr in attributes
        if isinstance(attr, dict)
        and attr.get("trait_type") == "NFT Number"
    ]
    if not numbers:
        return None, "missing"
    if (
        len(numbers) != 1
        or not isinstance(numbers[0], str)
        or re.fullmatch(r"[0-9]{4}", numbers[0]) is None
    ):
        return None, "invalid"
    return numbers[0], "explicit"


def _item_number(
    row: dict[str, Any], metadata: Any
) -> tuple[str | None, str]:
    (
        'Only an explicit NFT Number attribute, never the collection '
        'index.'
    )
    content = row.get("content")
    direct = _explicit_number(
        content.get("attributes") if isinstance(content, dict) else None
    )
    indexed: tuple[str | None, str] = (None, "missing")
    if (
        isinstance(metadata, dict)
        and metadata.get("is_indexed") is True
    ):
        infos = metadata.get("token_info")
        if not isinstance(infos, list):
            return None, "invalid"
        items = [
            info
            for info in infos
            if isinstance(info, dict)
            and info.get("type") == "nft_items"
        ]
        if len(items) > 1:
            return None, "invalid"
        if items:
            if items[0].get("valid") is False:
                return None, "invalid"
            extra = items[0].get("extra")
            indexed = _explicit_number(
                extra.get("attributes")
                if isinstance(extra, dict)
                else None
            )
    if direct[1] == "invalid" or indexed[1] == "invalid":
        return None, "invalid"
    if (
        direct[0] is not None
        and indexed[0] is not None
        and direct[0] != indexed[0]
    ):
        return None, "invalid"
    return direct if direct[0] is not None else indexed


def _numbered_rows(
    rows: list[dict[str, Any]], metadata: Any
) -> list[dict[str, Any]]:
    """Associate page metadata by exact canonical item address only."""
    by_address: dict[str, Any] = {}
    ambiguous: set[str] = set()
    if isinstance(metadata, dict):
        for key, value in metadata.items():
            try:
                address = canonicalize_ton_address(key)
            except (TypeError, ValueError):
                continue
            if address in by_address:
                ambiguous.add(address)
            by_address[address] = value
    enriched = []
    for row in rows:
        address = canonicalize_ton_address(row["address"])
        number, status = (
            (None, "invalid")
            if address in ambiguous
            else _item_number(
                row,
                by_address.get(address),
            )
        )
        enriched.append(
            {
                **row,
                "_inventory_number": number,
                "_inventory_number_status": status,
            }
        )
    return enriched


def parse_snapshot(
    rows: list[dict[str, Any]],
) -> tuple[SnapshotItem, ...]:
    if not rows:
        raise ValueError("empty collection snapshot is not coverage")
    found: dict[str, SnapshotItem] = {}
    indices: set[int] = set()
    expected: int | None = None
    for row in rows:
        collection = row["collection"]
        if (
            canonicalize_ton_address(row["collection_address"])
            != COLLECTION
            or canonicalize_ton_address(collection["address"])
            != COLLECTION
            or row["init"] is not True
            or not isinstance(row["on_sale"], bool)
        ):
            raise ValueError("invalid collection item")
        count = _uint(collection["next_item_index"], 256)
        if expected is not None and count != expected:
            raise ValueError("collection changed during pagination")
        expected = count
        item = SnapshotItem(
            canonicalize_ton_address(row["address"]),
            _uint(row["index"], 256),
            canonicalize_ton_address(row["owner_address"]),
            canonicalize_ton_address(row["real_owner"])
            if row.get("real_owner")
            else None,
            row["on_sale"],
            _uint(row["last_transaction_lt"], 64),
            row.get("_inventory_number"),
            row.get("_inventory_number_status", "missing"),
        )
        if item.nft_address in found or item.nft_index in indices:
            raise ValueError("duplicate collection item")
        found[item.nft_address] = item
        indices.add(item.nft_index)
    # The EFHC collection uses consecutive zero-based indices. An absent
    # item is ambiguous (burn, lag, pagination error); do not infer
    # absence.
    if (
        expected != len(found)
        or min(indices) != 0
        or max(indices) != len(found) - 1
    ):
        raise ValueError("incomplete collection snapshot")
    return tuple(
        sorted(found.values(), key=lambda item: item.nft_index)
    )


def parse_transfers(
    rows: list[dict[str, Any]],
    *,
    start_utime: int,
    end_utime: int,
) -> tuple[Transfer, ...]:
    found: dict[tuple[str, int], Transfer] = {}
    for row in rows:
        if (
            canonicalize_ton_address(row["nft_collection"])
            != COLLECTION
        ):
            raise ValueError("wrong transfer collection")
        if not isinstance(row["transaction_aborted"], bool):
            raise ValueError("missing transaction outcome")
        if row["transaction_aborted"]:
            continue
        timestamp = _uint(row["transaction_now"], 63)
        if not start_utime <= timestamp <= end_utime:
            raise ValueError("transfer outside requested window")
        transfer = Transfer(
            canonicalize_ton_address(row["nft_address"]),
            canonicalize_ton_address(row["old_owner"]),
            canonicalize_ton_address(row["new_owner"]),
            _uint(row["transaction_lt"], 64),
            _hash(row["transaction_hash"]),
            datetime.fromtimestamp(timestamp, UTC),
        )
        key = (transfer.nft_address, transfer.tx_lt)
        if key in found:
            raise ValueError(
                "duplicate transfer; pagination must be replayed"
            )
        found[key] = transfer
    return tuple(
        sorted(
            found.values(),
            key=lambda item: (item.tx_lt, item.nft_address),
        )
    )


async def paced_collection_read(method, *args, **kwargs):
    """Bounded pacing/retry for idempotent collection proof reads only.

    A persistent provider throttle still fails closed; never advance a
    qualification cursor or manufacture ownership evidence on failure.
    """
    for attempt in range(4):
        await asyncio.sleep(
            2.0 if attempt == 0 else 3.0 * 2 ** (attempt - 1)
        )
        try:
            return await method(*args, **kwargs)
        except Exception as exc:
            # SDK rate-limit exception observed on the deployed
            # transport.
            # Do not retry unrelated provider, auth or evidence errors.
            if (
                type(exc).__name__ != "ToncenterTooManyRequestsError"
                or attempt == 3
            ):
                raise


async def _pages(
    fetch: Callable[..., Awaitable[dict[str, Any]]],
    key: str,
    **params: Any,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
        payload = await paced_collection_read(
            fetch,
            COLLECTION,
            limit=PAGE_SIZE,
            offset=page * PAGE_SIZE,
            **params,
        )
        rows = payload.get(key) if isinstance(payload, dict) else None
        if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
            raise ValueError("unexpected TON Center page")
        if not all(isinstance(row, dict) for row in rows):
            raise ValueError("invalid TON Center row")
        result.extend(
            _numbered_rows(rows, payload.get("metadata"))
            if key == "nft_items"
            else rows
        )
        if len(rows) < PAGE_SIZE:
            return result
    raise ValueError("collection pagination budget exhausted")


async def read_collection(
    *,
    api_key: str,
    start_utime: int,
    end_utime: int,
) -> tuple[tuple[SnapshotItem, ...], tuple[Transfer, ...]]:
    """Observation only, using the existing TON Center SDK transport."""
    async with open_toncenter_reader(
        network="mainnet", api_key=api_key
    ) as reader:
        snapshot = parse_snapshot(
            await _pages(reader.nft_items_page, "nft_items")
        )
        transfers = parse_transfers(
            await _pages(
                reader.nft_transfers_page,
                "nft_transfers",
                start_utime=start_utime,
                end_utime=end_utime,
            ),
            start_utime=start_utime,
            end_utime=end_utime,
        )
    return snapshot, transfers
