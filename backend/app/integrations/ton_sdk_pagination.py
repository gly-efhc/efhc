(
    'Bounded SDK pagination; exhaustion is not proof of indexed '
    'coverage.'
)

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.domain.ton_provider_schedule import RequestAdmissionClosed


@dataclass(frozen=True, slots=True)
class ProviderScan:
    records: tuple[dict[str, Any], ...]
    exhausted: bool
    reason: str
    next_before_lt: int | None = None


def unsigned_int(value: object) -> int:
    (
        'Accept only explicit nonnegative integers / ASCII decimal '
        'strings.'
    )
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    raise ValueError("invalid unsigned integer")


def _rows(page: dict[str, Any], key: str) -> list[dict[str, Any]]:
    rows = page.get(key)
    if not isinstance(rows, list) or any(
        not isinstance(x, dict) for x in rows
    ):
        raise ValueError("invalid provider page")
    return rows


def _validate_bounds(limit: int, max_pages: int) -> None:
    if not 1 <= limit <= 1000 or max_pages < 1:
        raise ValueError("invalid pagination budget")


async def scan_tonapi(
    fetch: Callable[..., Awaitable[dict[str, Any]]],
    *,
    jetton: bool,
    since_utime: int,
    limit: int,
    max_pages: int,
    resume_before_lt: int | None = None,
    end_utime: int | None = None,
    confirm_empty_after_budget: bool = False,
) -> ProviderScan:
    (
        'Follow Jetton next_from or native transaction LT, not '
        'start_date.\n\n    No financial side effects. An exhausted '
        'result still requires independent\n    indexer '
        'freshness/identity checks before advancing durable progress.\n'
        '    '
    )
    _validate_bounds(limit, max_pages)
    if (
        type(since_utime) is not int
        or since_utime < 0
        or (
            end_utime is not None
            and (type(end_utime) is not int or end_utime <= since_utime)
        )
    ):
        raise ValueError("invalid scan window")
    records: list[dict[str, Any]] = []
    if resume_before_lt is not None and (
        type(resume_before_lt) is not int or resume_before_lt <= 0
    ):
        raise ValueError("invalid resume cursor")
    before = resume_before_lt
    last_lt: int | None = None
    for _ in range(max_pages):
        try:
            page = await fetch(limit=limit, before_lt=before)
            rows = _rows(
                page, "operations" if jetton else "transactions"
            )
            if len(rows) > limit:
                raise ValueError("provider exceeded requested limit")
        except RequestAdmissionClosed:
            # Normal cutoff: retain prior rows, do not claim coverage or
            # a cursor.
            return ProviderScan(
                tuple(records), False, "admission_cutoff"
            )
        except Exception as exc:
            if not records:
                raise
            # Preserve already received rows for diagnostics/recovery.
            # No continuation cursor or coverage is granted after a
            # failed page.
            return ProviderScan(
                tuple(records),
                False,
                "page_error:" + type(exc).__name__,
            )
        for row in rows:
            try:
                lt = unsigned_int(row.get("lt"))
                utime = unsigned_int(row.get("utime"))
            except ValueError:
                return ProviderScan(
                    tuple(records), False, "invalid_row"
                )
            if (last_lt is not None and lt > last_lt) or (
                before is not None and lt >= before
            ):
                return ProviderScan(
                    tuple(records), False, "nondecreasing_lt"
                )
            last_lt = lt
            if utime >= since_utime and (
                end_utime is None or utime <= end_utime
            ):
                records.append(row)
        if not rows:
            if jetton and page.get("next_from") is not None:
                return ProviderScan(
                    tuple(records), False, "empty_with_cursor"
                )
            return ProviderScan(tuple(records), True, "end_of_history")
        # Do not infer a time boundary from LT alone across different
        # accounts
        # in Jetton history. Continue until explicit exhaustion or
        # budget.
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
            return ProviderScan(
                tuple(records), False, "nondecreasing_cursor"
            )
        before = next_lt
    # Positive-discovery callers preserve their data-page budget while
    # allowing one explicit empty continuation confirmation. A nonempty
    # probe cannot be consumed or mark this window complete.
    if confirm_empty_after_budget:
        try:
            page = await fetch(limit=1, before_lt=before)
            rows = _rows(
                page, "operations" if jetton else "transactions"
            )
            if len(rows) > 1:
                raise ValueError("provider exceeded requested limit")
            if not rows:
                if jetton and page.get("next_from") is not None:
                    return ProviderScan(
                        tuple(records), False, "empty_with_cursor"
                    )
                return ProviderScan(
                    tuple(records), True, "end_of_history"
                )
            try:
                lt = unsigned_int(rows[0].get("lt"))
                unsigned_int(rows[0].get("utime"))
            except ValueError:
                return ProviderScan(
                    tuple(records), False, "invalid_row"
                )
            if before is None or lt >= before:
                return ProviderScan(
                    tuple(records), False, "nondecreasing_cursor"
                )
        except RequestAdmissionClosed:
            return ProviderScan(
                tuple(records), False, "admission_cutoff"
            )
        except Exception as exc:
            if not records:
                raise
            return ProviderScan(
                tuple(records), False,
                "page_error:" + type(exc).__name__,
            )
    # This cursor is a continuation candidate, not a coverage watermark.
    # Persist only with durable handling of all returned records.
    return ProviderScan(tuple(records), False, "page_budget", before)


async def scan_toncenter(
    fetch: Callable[..., Awaitable[dict[str, Any]]],
    *,
    jetton: bool,
    start_utime: int,
    end_utime: int,
    limit: int,
    max_pages: int,
    resume_before_lt: int | None = None,
    confirm_empty_after_budget: bool = False,
) -> ProviderScan:
    (
        'Seek by exclusive LT, never persist a moving offset.\n\n    '
        "Before moving below a page's minimum LT, independently fetch "
        'the entire\n    equal-LT group (inclusive start_lt=end_lt). '
        'Reject a saturated group\n    instead of skipping ties. The '
        'persisted cursor is only a hint for the\n    uncovered '
        'window: after draining, replay from its head for late '
        'indexing.\n    No endpoint result alone proves complete index '
        'coverage.\n    '
    )
    _validate_bounds(limit, max_pages)
    if (
        type(start_utime) is not int
        or type(end_utime) is not int
        or not 0 <= start_utime < end_utime
        or (
            resume_before_lt is not None
            and (
                type(resume_before_lt) is not int
                or not 0 < resume_before_lt < 2**63
            )
        )
    ):
        raise ValueError("invalid scan window or cursor")
    records: list[dict[str, Any]] = []
    seen: dict[tuple[str, int], dict[str, Any]] = {}
    before = resume_before_lt
    key = "jetton_transfers" if jetton else "transactions"

    def identity(row):
        lt = unsigned_int(row.get("transaction_lt" if jetton else "lt"))
        ts = unsigned_int(
            row.get("transaction_now" if jetton else "now")
        )
        tx_hash = row.get("transaction_hash" if jetton else "hash")
        if (
            not 0 < lt < 2**63
            or not isinstance(tx_hash, str)
            or not tx_hash
        ):
            raise ValueError("invalid transaction identity")
        if not start_utime <= ts <= end_utime:
            raise ValueError("out of fixed time window")
        return tx_hash, lt

    for _ in range(max_pages):
        try:
            query = {
                "limit": limit,
                "offset": 0,
                "start_utime": start_utime,
                "end_utime": end_utime,
            }
            if before is not None:
                query["end_lt"] = before - 1
            rows = _rows(await fetch(**query), key)
            if len(rows) > limit:
                raise ValueError("provider exceeded requested limit")
            if not rows:
                return ProviderScan(
                    tuple(records), True, "end_of_history"
                )
            last_lt = None
            page_boundary: dict[tuple[str, int], dict[str, Any]] = {}
            for row in rows:
                try:
                    ident = identity(row)
                except ValueError:
                    return ProviderScan(
                        tuple(records), False, "invalid_row"
                    )
                lt = ident[1]
                if (
                    ident in seen
                    or (before is not None and lt >= before)
                    or (last_lt is not None and lt > last_lt)
                ):
                    return ProviderScan(
                        tuple(records), False, "unstable_window"
                    )
                if lt != last_lt:
                    page_boundary = {}
                last_lt = lt
                page_boundary[ident] = row
                seen[ident] = row
                records.append(row)
            # The indexer may return multiple transactions at the same
            # LT.
            # Do not rely on their order or advance across a truncated
            # tie.
            group = _rows(
                await fetch(
                    limit=1000,
                    offset=0,
                    start_utime=start_utime,
                    end_utime=end_utime,
                    start_lt=last_lt,
                    end_lt=last_lt,
                ),
                key,
            )
            if len(group) >= 1000:
                return ProviderScan(
                    tuple(records), False, "boundary_saturated"
                )
            ties = {}
            for row in group:
                ident = identity(row)
                if ident[1] != last_lt or ident in ties:
                    return ProviderScan(
                        tuple(records), False, "unstable_window"
                    )
                ties[ident] = row
            if any(
                ties.get(ident) != row
                for ident, row in page_boundary.items()
            ):
                return ProviderScan(
                    tuple(records), False, "boundary_conflict"
                )
            for ident, row in ties.items():
                if ident not in seen:
                    seen[ident] = row
                    records.append(row)
            before = last_lt
        except RequestAdmissionClosed:
            return ProviderScan(
                tuple(records), False, "admission_cutoff"
            )
        except Exception as exc:
            if not records:
                raise
            return ProviderScan(
                tuple(records),
                False,
                "page_error:" + type(exc).__name__,
            )
    # An explicit empty continuation is required even after a short
    # data page. This one-row probe leaves the data-page budget intact.
    if confirm_empty_after_budget:
        try:
            if before is None:
                raise ValueError("missing continuation")
            rows = _rows(await fetch(
                limit=1, offset=0, start_utime=start_utime,
                end_utime=end_utime, end_lt=before - 1,
            ), key)
            if len(rows) > 1:
                raise ValueError("provider exceeded requested limit")
            if not rows:
                return ProviderScan(
                    tuple(records), True, "end_of_history"
                )
            try:
                ident = identity(rows[0])
            except ValueError:
                return ProviderScan(
                    tuple(records), False, "invalid_row"
                )
            if ident in seen or ident[1] >= before:
                return ProviderScan(
                    tuple(records), False, "unstable_window"
                )
        except RequestAdmissionClosed:
            return ProviderScan(
                tuple(records), False, "admission_cutoff"
            )
        except Exception as exc:
            if not records:
                raise
            return ProviderScan(
                tuple(records), False,
                "page_error:" + type(exc).__name__,
            )
    return ProviderScan(tuple(records), False, "page_budget", before)
