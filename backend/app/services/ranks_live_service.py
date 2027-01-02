"""Shared on-demand rank views; durable hourly ranking remains separate."""
from __future__ import annotations

import asyncio
from array import array
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, localcontext
from time import monotonic
from types import MappingProxyType

from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.crud import ranks_crud as crud
from app.identity.nonfinancial_owner import resolve_nonfinancial_read_owner
from app.lib.time import utcnow
from app.services.ranks_service import (
    ADVISORY_LOCK_KEY,
    RankRow,
    RankSnapshotMeta,
)
from app.utils.cursor_codec import decode_cursor, encode_cursor
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)
MIN_REFRESH_SECONDS = 60
BUSY_RETRY_SECONDS = 2
MAX_PAGE_SIZE = 100
_SCORE_BYTES = 16
_SCORE_SCALE = 100_000_000


class RankSnapshotUnavailable(RuntimeError):
    """No fresh qualified live rank available."""


def _atomic_score(value: object) -> int:
    # This is a storage encoding, not a new generation/rounding formula.
    # Preserve the exact existing SQL D8 score; fail rather than round.
    with localcontext() as ctx:
        ctx.prec = 80
        score = Decimal(str(value))
        scaled = score * _SCORE_SCALE
        if (
            not score.is_finite()
            or score < 0
            or scaled != scaled.to_integral_value()
            or scaled >= 2 ** (_SCORE_BYTES * 8)
        ):
            raise ValueError("unqualified live rank score")
        return int(scaled)


@dataclass(frozen=True, slots=True)
class LiveRankSnapshot:
    meta: RankSnapshotMeta
    gids: memoryview
    ranks: memoryview
    scores: bytes
    positions: Mapping[int, int]

    def __len__(self) -> int:
        return len(self.gids)

    def score(self, index: int) -> str:
        start = index * _SCORE_BYTES
        value = int.from_bytes(
            self.scores[start : start + _SCORE_BYTES], "big"
        )
        whole, fraction = divmod(value, _SCORE_SCALE)
        return f"{whole}.{fraction:08d}"


class _SnapshotBuilder:
    def __init__(self) -> None:
        self.gids = array("Q")
        self.ranks = array("Q")
        self.scores = bytearray()
        self.positions: dict[int, int] = {}
        self.previous_score: int | None = None

    def add(self, gid: int, rank: int, score: object) -> None:
        atomic = _atomic_score(score)
        if gid <= 0 or rank <= 0 or gid in self.positions:
            raise ValueError("unqualified live rank identity")
        if self.previous_score is None:
            if rank != 1:
                raise ValueError("unqualified first live rank")
        else:
            previous_rank = self.ranks[-1]
            if (
                atomic > self.previous_score
                or (
                    atomic == self.previous_score
                    and (rank != previous_rank or gid <= self.gids[-1])
                )
                or (
                    atomic < self.previous_score
                    and rank != previous_rank + 1
                )
            ):
                raise ValueError("unqualified live rank order")
        self.positions[gid] = len(self.gids)
        self.gids.append(gid)
        self.ranks.append(rank)
        self.scores.extend(atomic.to_bytes(_SCORE_BYTES, "big"))
        self.previous_score = atomic

    def freeze(self, as_of: datetime) -> LiveRankSnapshot:
        return LiveRankSnapshot(
            RankSnapshotMeta(as_of, len(self.gids)),
            memoryview(self.gids).toreadonly(),
            memoryview(self.ranks).toreadonly(),
            bytes(self.scores),
            MappingProxyType(self.positions),
        )


async def _load_live_snapshot() -> LiveRankSnapshot | None:
    # Independent read session owns the same lock as the durable hourly
    # writer. No commit/data writes, no collision with hourly calculation.
    async with db_session() as db:
        locked = await crud.try_advisory_xact_lock(db, ADVISORY_LOCK_KEY)
        try:
            if not locked.scalar_one_or_none():
                return None
            as_of = utcnow()
            builder = _SnapshotBuilder()
            result = await crud.stream_current_rank_snapshot(db, as_of=as_of)
            try:
                seen_guard = False
                async for valid, gid, score, rank in result:
                    seen_guard = True
                    if valid is not True:
                        raise ValueError("unqualified live rank projection")
                    if gid is None:
                        # Empty active set: explicit valid guard, no row.
                        if (
                            score is not None or rank is not None or builder.gids
                        ):
                            raise ValueError("invalid empty rank projection")
                        continue
                    builder.add(int(gid), int(rank), score)
                if not seen_guard:
                    raise ValueError("missing live rank projection guard")
            finally:
                await result.close()
            return builder.freeze(as_of)
        finally:
            await db.rollback()


class LiveRankCache:
    """One in-flight snapshot in the current single API process."""

    def __init__(self, *, clock: Callable[[], float] = monotonic) -> None:
        self._clock = clock
        self._lock = asyncio.Lock()
        self._snapshot: LiveRankSnapshot | None = None
        self._last_attempt: float | None = None
        self._busy_until = 0.0
        self._failed = False

    async def get(
        self,
        loader: Callable[[], Awaitable[LiveRankSnapshot | None]],
        *,
        refresh: bool,
    ) -> LiveRankSnapshot:
        if not refresh and self._snapshot is not None:
            return self._snapshot
        async with self._lock:
            if not refresh and self._snapshot is not None:
                return self._snapshot
            now = self._clock()
            if (
                self._last_attempt is not None
                and now - self._last_attempt < MIN_REFRESH_SECONDS
            ):
                if self._failed or self._snapshot is None:
                    raise RankSnapshotUnavailable("live rank unavailable")
                return self._snapshot
            if now < self._busy_until:
                if self._failed or self._snapshot is None:
                    raise RankSnapshotUnavailable("live rank unavailable")
                return self._snapshot
            try:
                candidate = await loader()
            except asyncio.CancelledError:
                self._last_attempt = self._clock()
                self._failed = True
                raise
            except Exception as exc:
                self._last_attempt = self._clock()
                self._failed = True
                logger.warning(
                    "live rank qualification failed: %s", type(exc).__name__
                )
                raise RankSnapshotUnavailable(
                    "live rank unavailable"
                ) from exc
            if candidate is not None:
                # An actual global calculation is throttled from completion.
                self._last_attempt = self._clock()
                self._busy_until = 0.0
                self._snapshot = candidate
                self._failed = False
            else:
                # The hourly scheduler owns the lock. No projection ran.
                # Retry lock acquisition only on a new request, after 2s.
                self._busy_until = self._clock() + BUSY_RETRY_SECONDS
            # A busy hourly lock may serve the previous coherent generation.
            if self._snapshot is None or self._failed:
                raise RankSnapshotUnavailable("live rank unavailable")
            return self._snapshot


_cache = LiveRankCache()


async def _current_snapshot(*, refresh: bool = True) -> LiveRankSnapshot:
    return await _cache.get(_load_live_snapshot, refresh=refresh)


def encode_live_cursor(
    meta: RankSnapshotMeta, item: RankRow, *, before: bool = False
) -> str:
    return encode_cursor({
        "v": 2,
        "snapshot_at": meta.snapshot_at.isoformat(),
        "pos": item.rank,
        "global_id": item.global_id,
        **({"direction": "before"} if before else {}),
    })


def _cursor_offset(
    snap: LiveRankSnapshot, cursor: str
) -> tuple[int, bool] | None:
    try:
        payload = decode_cursor(cursor)
        gid, pos = int(payload["global_id"]), int(payload["pos"])
        index = snap.positions[gid]
        if (
            payload.get("v") != 2
            or payload.get("snapshot_at") != snap.meta.snapshot_at.isoformat()
            or pos != snap.ranks[index]
            or payload.get("direction") not in (None, "before")
        ):
            return None
        return index, payload.get("direction") == "before"
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


async def _visible_rows(
    db: AsyncSession, snap: LiveRankSnapshot, indices: list[int]
) -> list[RankRow]:
    if not indices:
        return []
    ids = [int(snap.gids[i]) for i in indices]
    result = await crud.read_live_rank_profiles(db, ids)
    profiles = {int(gid): (name, bool(vip)) for gid, name, vip in result}
    rows = []
    for i, gid in zip(indices, ids, strict=True):
        name, vip = profiles.get(gid, (None, False))
        rows.append(RankRow(
            gid, name, snap.score(i), int(snap.ranks[i]), vip
        ))
    return rows


async def get_my_plus_top(
    db: AsyncSession, *, global_id: int, limit: int = 100,
    cursor: str | None = None, force_refresh: bool = False,
    max_age_minutes: int = 10,
) -> tuple[RankRow | None, list[RankRow], RankSnapshotMeta, str | None]:
    _ = cursor, force_refresh, max_age_minutes
    owner = await resolve_nonfinancial_read_owner(db, global_id=int(global_id))
    snap = await _current_snapshot()
    own = snap.positions.get(int(owner.global_id))
    cap = min(MAX_PAGE_SIZE, max(1, int(limit)))
    top_indices = [
        i for i in range(min(len(snap), cap + 1)) if i != own
    ][:cap]
    indices = ([own] if own is not None else []) + top_indices
    rows = await _visible_rows(db, snap, indices)
    me = rows[0] if own is not None else None
    top = rows[1:] if own is not None else rows
    next_cursor = None
    if top_indices:
        last = top_indices[-1]
        remaining = len(snap) - last - 1
        if own is not None and own > last:
            remaining -= 1
        if remaining > 0:
            next_cursor = encode_live_cursor(snap.meta, top[-1])
    return me, top, snap.meta, next_cursor


async def list_top_page(
    db: AsyncSession, *, limit: int = 100, cursor: str | None = None,
    force_refresh: bool = False, max_age_minutes: int = 10,
    global_read: bool = True,
) -> tuple[list[RankRow], RankSnapshotMeta, str | None]:
    _ = force_refresh, max_age_minutes, global_read
    # Cursor continuation never triggers an extra global calculation.
    snap = await _current_snapshot(refresh=cursor is None)
    cap = min(MAX_PAGE_SIZE, max(1, int(limit)))
    start, stop, before = 0, min(cap, len(snap)), False
    if cursor:
        offset = _cursor_offset(snap, cursor)
        if offset is None:
            # Controlled reset: new epoch, no rows from an incompatible cursor.
            return [], snap.meta, None
        index, before = offset
        if before:
            start, stop = max(0, index - cap), index
        else:
            start = index + 1
            stop = min(start + cap, len(snap))
    rows = await _visible_rows(db, snap, list(range(start, stop)))
    next_cursor = None
    if rows and ((before and start > 0) or (not before and stop < len(snap))):
        next_cursor = encode_live_cursor(
            snap.meta, rows[0] if before else rows[-1], before=before
        )
    return rows, snap.meta, next_cursor


async def get_user_rank_context(
    db: AsyncSession, *, global_id: int, radius: int = 2,
    force_refresh: bool = False, max_age_minutes: int = 10,
) -> tuple[list[RankRow], RankSnapshotMeta, str | None, str | None]:
    _ = force_refresh, max_age_minutes
    owner = await resolve_nonfinancial_read_owner(db, global_id=int(global_id))
    snap = await _current_snapshot()
    index = snap.positions.get(int(owner.global_id))
    if index is None:
        return [], snap.meta, None, None
    radius = min(20, max(0, int(radius)))
    start, stop = max(0, index - radius), min(len(snap), index + radius + 1)
    rows = await _visible_rows(db, snap, list(range(start, stop)))
    next_cursor = (
        encode_live_cursor(snap.meta, rows[-1])
        if stop < len(snap) else None
    )
    previous_cursor = (
        encode_live_cursor(snap.meta, rows[0], before=True)
        if start > 0 else None
    )
    return rows, snap.meta, next_cursor, previous_cursor
