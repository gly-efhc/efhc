"""Bounded SDK pagination; exhaustion is not proof of indexed coverage."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.scheduler.ton_provider_schedule import RequestAdmissionClosed


@dataclass(frozen=True, slots=True)
class ProviderScan:
    records: tuple[dict[str, Any], ...]
    exhausted: bool
    reason: str
    next_before_lt: int | None = None


def unsigned_int(value: object) -> int:
    """Accept only explicit nonnegative integers / ASCII decimal strings."""
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    raise ValueError("invalid unsigned integer")


def _rows(page: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = page.get(key)
    if not isinstance(rows, list) or any(not isinstance(x, dict) for x in rows):
        raise ValueError("invalid provider page")
    return rows


def _validate_bounds(limit: int, max_pages: int) -> None:
    if not 1 <= limit <= 1000 or max_pages < 1:
        raise ValueError("invalid pagination budget")


async def scan_tonapi(
    fetch: Callable[..., Awaitable[dict[str, Any]]],
    *, jetton: bool, since_utime: int, limit: int, max_pages: int,
    resume_before_lt: int | None = None, end_utime: int | None = None,
) -> ProviderScan:
    """Follow Jetton next_from or native transaction LT, not start_date.

    No financial side effects. An exhausted result still requires independent
    indexer freshness/identity checks before advancing durable progress.
    """
    _validate_bounds(limit, max_pages)
    if type(since_utime) is not int or since_utime < 0 or (
        end_utime is not None and (type(end_utime) is not int or end_utime <= since_utime)
    ):
        raise ValueError("invalid scan window")
    records: list[dict[str, Any]] = []
    if resume_before_lt is not None and (type(resume_before_lt) is not int or resume_before_lt <= 0):
        raise ValueError("invalid resume cursor")
    before = resume_before_lt
    last_lt: int | None = None
    for _ in range(max_pages):
        try:
            page = await fetch(limit=limit, before_lt=before)
            rows = _rows(page, "operations" if jetton else "transactions")
            if len(rows) > limit:
                raise ValueError("provider exceeded requested limit")
        except RequestAdmissionClosed:
            # Normal cutoff: retain prior rows, do not claim coverage or a cursor.
            return ProviderScan(tuple(records), False, "admission_cutoff")
        except Exception as exc:
            if not records:
                raise
            # Preserve already received rows for diagnostics/recovery.
            # No continuation cursor or coverage is granted after a failed page.
            return ProviderScan(tuple(records), False, "page_error:" + type(exc).__name__)
        for row in rows:
            try:
                lt = unsigned_int(row.get("lt"))
                utime = unsigned_int(row.get("utime"))
            except ValueError:
                return ProviderScan(tuple(records), False, "invalid_row")
            if (last_lt is not None and lt > last_lt) or (
                before is not None and lt >= before
            ):
                return ProviderScan(tuple(records), False, "nondecreasing_lt")
            last_lt = lt
            if utime >= since_utime and (end_utime is None or utime <= end_utime):
                records.append(row)
        if not rows:
            if jetton and page.get("next_from") is not None:
                return ProviderScan(tuple(records), False, "empty_with_cursor")
            return ProviderScan(tuple(records), True, "end_of_history")
        # Do not infer a time boundary from LT alone across different accounts
        # in Jetton history. Continue until explicit exhaustion or budget.
        raw_next = page.get("next_from") if jetton else last_lt
        if raw_next is None:
            return ProviderScan(tuple(records), True, "end_of_history")
        try:
            next_lt = unsigned_int(raw_next)
        except ValueError:
            return ProviderScan(tuple(records), False, "invalid_cursor")
        if next_lt == 0:
            return ProviderScan(tuple(records), True, "end_of_history")
        if before is not None and next_lt >= before:
            return ProviderScan(tuple(records), False, "nondecreasing_cursor")
        before = next_lt
    # This cursor is a continuation candidate, not a coverage watermark.
    # Persist only with durable handling of all returned records.
    return ProviderScan(tuple(records), False, "page_budget", before)


async def scan_toncenter(
    fetch: Callable[..., Awaitable[dict[str, Any]]],
    *, jetton: bool, start_utime: int, end_utime: int,
    limit: int, max_pages: int,
) -> ProviderScan:
    """Bound the offset query to a fixed time window, detect moving pages.

    Exhaustion is only endpoint exhaustion: the caller must establish
    snapshot stability/indexer coverage independently.
    """
    _validate_bounds(limit, max_pages)
    if not 0 <= start_utime < end_utime:
        raise ValueError("invalid scan window")
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    offset = 0
    last_lt: int | None = None
    for _ in range(max_pages):
        try:
            page = await fetch(
                limit=limit, offset=offset, start_utime=start_utime,
                end_utime=end_utime,
            )
            rows = _rows(page, "jetton_transfers" if jetton else "transactions")
            if len(rows) > limit:
                raise ValueError("provider exceeded requested limit")
        except RequestAdmissionClosed:
            # Normal cutoff: retain prior rows, do not claim coverage or a cursor.
            return ProviderScan(tuple(records), False, "admission_cutoff")
        except Exception as exc:
            if not records:
                raise
            # Preserve already received rows for diagnostics/recovery.
            # No continuation cursor or coverage is granted after a failed page.
            return ProviderScan(tuple(records), False, "page_error:" + type(exc).__name__)
        if not rows:
            return ProviderScan(tuple(records), True, "end_of_history")
        for row in rows:
            try:
                lt = unsigned_int(row.get("transaction_lt" if jetton else "lt"))
                ts = unsigned_int(row.get("transaction_now" if jetton else "now"))
                tx_hash = row.get("transaction_hash" if jetton else "hash")
                if not isinstance(tx_hash, str) or not tx_hash:
                    raise ValueError("missing transaction hash")
            except ValueError:
                return ProviderScan(tuple(records), False, "invalid_row")
            identity = (tx_hash, lt)
            if (
                identity in seen
                or (last_lt is not None and lt > last_lt)
                or not start_utime <= ts <= end_utime
            ):
                return ProviderScan(tuple(records), False, "unstable_window")
            seen.add(identity)
            last_lt = lt
            records.append(row)
        offset += len(rows)
    return ProviderScan(tuple(records), False, "page_budget")
