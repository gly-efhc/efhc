(
    'Материализованный current ranking в ``users`` по canonical '
    '``global_id``.'
)

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from app.core.logging_core import get_logger
from app.crud import ranks_crud as crud
from app.crud.temporal_energy_projection import project_owner_generation
from app.deps import d8
from app.identity.nonfinancial_owner import (
    resolve_nonfinancial_read_owner,
)
from app.lib.time import utcnow
from app.utils.cursor_codec import decode_cursor, encode_cursor
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger(__name__)

ADVISORY_LOCK_KEY = 0x45F1_00AB
META_TIME_KEY = "ranks.last_snapshot_at"
META_TOTAL_KEY = "ranks.total_users"
HOURLY_CLAIM_KEY = "ranks.last_hourly_claim_at"


@dataclass(frozen=True)
class RankRow:
    global_id: int
    username: str | None
    total_kwh: str
    rank: int
    is_vip: bool


@dataclass(frozen=True)
class RankSnapshotMeta:
    (
        'Compatibility DTO: metadata current ranking calculation, не '
        'history snapshot.'
    )

    snapshot_at: datetime
    total_users: int


async def rebuild_rank_snapshot(
    db: AsyncSession,
    *,
    force_refresh: bool = False,
    limit_users: int | None = None,
) -> RankSnapshotMeta:
    (
        'Явно пересчитать current ranking fields в ``users``.\n\n    '
        'Имя функции сохранено как internal compatibility seam. '
        'Исторические\n    snapshot/cache tables больше не являются '
        'authority и не используются.\n    '
    )

    _ = force_refresh
    _ = limit_users
    if not await _try_advisory_xact_lock(db, ADVISORY_LOCK_KEY):
        meta = await _current_meta(db)
        await db.rollback()
        if meta is not None:
            return meta
        return RankSnapshotMeta(utcnow(), 0)
    return await _rebuild_rank_snapshot_locked(
        db,
        snapshot_at=utcnow(),
        hourly_claim_at=None,
    )


async def run_hourly_rank_update_if_due(
    db: AsyncSession,
    *,
    now: datetime | None = None,
) -> tuple[RankSnapshotMeta, bool, datetime]:
    (
        'At most one published ranking per UTC hour; missed hours are '
        'not replayed.'
    )

    current_time = (now or utcnow()).astimezone(UTC)
    due_hour = _ranking_due_hour(current_time)
    if not await _try_advisory_xact_lock(db, ADVISORY_LOCK_KEY):
        meta = await _current_meta(db)
        await db.rollback()
        return (
            meta or RankSnapshotMeta(current_time, 0),
            False,
            due_hour,
        )

    claim_hour = await _current_hourly_claim(db)
    meta = await _current_meta(db)
    if (
        claim_hour is not None
        and claim_hour >= due_hour
        and meta is not None
    ):
        await db.rollback()
        return meta, False, due_hour

    rebuilt = await _rebuild_rank_snapshot_locked(
        db,
        snapshot_at=current_time,
        hourly_claim_at=due_hour,
    )
    return rebuilt, True, due_hour


def _ranking_due_hour(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(
        minute=0, second=0, microsecond=0
    )


async def _rebuild_rank_snapshot_locked(
    db: AsyncSession,
    *,
    snapshot_at: datetime,
    hourly_claim_at: datetime | None,
) -> RankSnapshotMeta:
    # Use one actual UTC instant for the entire calculation. Preserve
    # subsecond checkpoint safety internally; publish second precision.
    published_at = snapshot_at.replace(microsecond=0)
    started = perf_counter()
    cleared = await crud.clear_inactive_ranks(db)
    rank_started = perf_counter()
    result = await crud.write_current_ranks(db, snapshot_at)
    rank_elapsed_ms = (perf_counter() - rank_started) * 1000
    _, changed = result
    total_users = int(
        (await crud.count_active_users(db)).scalar_one() or 0
    )
    await _write_meta(
        db,
        snapshot_at=published_at,
        total_users=total_users,
        hourly_claim_at=hourly_claim_at,
    )
    await db.commit()
    logger.info(
        (
            'ranks current state complete users=%s dense_rank=true '
            'hourly_claim=%s changed=%s cleared=%s '
            'projection_write_ms=%.3f transaction_ms=%.3f'
        ),
        total_users,
        hourly_claim_at.isoformat() if hourly_claim_at else "manual",
        int(changed),
        max(0, cleared.rowcount),
        rank_elapsed_ms,
        (perf_counter() - started) * 1000,
    )
    return RankSnapshotMeta(published_at, total_users)


async def get_user_rank_and_top(
    db: AsyncSession,
    *,
    global_id: int,
    top_limit: int = 100,
) -> tuple[RankRow | None, list[RankRow], RankSnapshotMeta]:
    owner = await resolve_nonfinancial_read_owner(
        db, global_id=int(global_id)
    )
    meta = await _current_meta(db)
    if meta is None:
        return None, [], RankSnapshotMeta(utcnow(), 0)

    me_result = await crud.read_current_owner(db, int(owner.global_id))
    me_raw = me_result.fetchone()
    top_result = await crud.read_current_top(db, max(1, int(top_limit)))
    rows = ([me_raw] if me_raw is not None else []) + list(
        top_result.fetchall()
    )
    projected = await _current_rank_rows(db, rows, as_of=utcnow())
    me = next(
        (
            item
            for item in projected
            if item.global_id == int(owner.global_id)
        ),
        None,
    )
    top = [
        item
        for item in projected
        if item.global_id != int(owner.global_id)
    ]
    return me, top, meta


async def get_leaderboard_page(
    db: AsyncSession,
    *,
    after_cursor: str | None,
    page_size: int = 100,
    global_read: bool = True,
) -> tuple[list[RankRow], str | None, RankSnapshotMeta]:
    """Вернуть provider-neutral cursor page current ranking."""

    _ = global_read
    meta = await _current_meta(db)
    if meta is None:
        return [], None, RankSnapshotMeta(utcnow(), 0)

    page_limit = max(1, int(page_size))
    params: dict[str, Any] = {"limit": page_limit + 1}
    after = False
    before = False
    if after_cursor:
        try:
            payload = decode_cursor(after_cursor)
            params["pos"] = int(payload.get("pos") or 0)
            params["global_id"] = int(payload.get("global_id") or 0)
            after = True
            before = payload.get("direction") == "before"
        except Exception as exc:
            logger.warning("invalid ranks cursor: %s", exc)

    result = (
        await crud.read_current_page(
            db, params, after=after, before=True
        )
        if before
        else await crud.read_current_page(db, params, after=after)
    )
    fetched = await _current_rank_rows(
        db, result.fetchall(), as_of=utcnow()
    )
    has_more = len(fetched) > page_limit
    items = fetched[:page_limit]
    if before:
        items.reverse()
    next_cursor = None
    if has_more and items:
        last = items[0] if before else items[-1]
        next_cursor = encode_cursor(
            {
                "pos": last.rank,
                "global_id": last.global_id,
                **({"direction": "before"} if before else {}),
            }
        )
    return items, next_cursor, meta


async def get_user_rank_context(
    db: AsyncSession,
    *,
    global_id: int,
    radius: int = 2,
    force_refresh: bool = False,
    max_age_minutes: int = 10,
) -> tuple[list[RankRow], RankSnapshotMeta]:
    (
        'Вернуть bounded context вокруг сохранённой backend позиции '
        'owner.'
    )

    owner = await resolve_nonfinancial_read_owner(
        db, global_id=int(global_id)
    )
    _ = force_refresh
    _ = max_age_minutes
    meta = await _current_meta(db)
    if meta is None:
        return [], RankSnapshotMeta(utcnow(), 0)
    result = await crud.read_owner_context(
        db, int(owner.global_id), max(0, min(int(radius), 20))
    )
    items = await _current_rank_rows(
        db, result.fetchall(), as_of=utcnow()
    )
    return items, meta


async def _current_meta(db: AsyncSession) -> RankSnapshotMeta | None:
    result = await crud.read_meta(db, META_TIME_KEY, META_TOTAL_KEY)
    values = {str(row[0]): str(row[1]) for row in result.fetchall()}
    raw_time = values.get(META_TIME_KEY, "").strip()
    if not raw_time:
        return None
    try:
        snapshot_at = datetime.fromisoformat(raw_time)
        if snapshot_at.tzinfo is None:
            snapshot_at = snapshot_at.replace(tzinfo=UTC)
        total_users = int(values.get(META_TOTAL_KEY, "0"))
    except (TypeError, ValueError):
        return None
    return RankSnapshotMeta(snapshot_at, max(0, total_users))


async def _current_hourly_claim(db: AsyncSession) -> datetime | None:
    result = await crud.read_hourly_claim(db, HOURLY_CLAIM_KEY)
    raw = result.scalar_one_or_none()
    if raw is None or not str(raw).strip():
        return None
    try:
        value = datetime.fromisoformat(str(raw).strip())
        if value.tzinfo is None:
            raise ValueError("UTC hour required")
        return _ranking_due_hour(value)
    except ValueError:
        logger.warning("invalid persistent ranks hourly claim: %r", raw)
        return None


async def _write_meta(
    db: AsyncSession,
    *,
    snapshot_at: datetime,
    total_users: int,
    hourly_claim_at: datetime | None = None,
) -> None:
    await crud.write_setting(db, META_TIME_KEY, snapshot_at.isoformat())
    await crud.write_setting(db, META_TOTAL_KEY, str(total_users))
    if hourly_claim_at is not None:
        await crud.write_setting(
            db, HOURLY_CLAIM_KEY, hourly_claim_at.isoformat()
        )


async def _current_rank_rows(
    db: AsyncSession, rows, *, as_of: datetime
) -> list[RankRow]:
    (
        'All displayed current energy uses the same read-only '
        'projection.\n\n    Stored hourly positions remain fixed; '
        'current energy may change between\n    snapshots. No '
        'user-triggered ranking or financial settlement.\n    '
    )
    rows = list(rows)
    ids = sorted(
        {
            int(row[0])
            for row in rows
            if row is not None
            and row[0] is not None
            and row[4] is not None
        }
    )
    projections = {}
    for start in range(0, len(ids), 1000):
        projections.update(
            await project_owner_generation(
                db, global_ids=ids[start : start + 1000], as_of=as_of
            )
        )
    out = []
    for row in rows:
        item = _rank_from_row(row)
        if item is None:
            continue
        if item.global_id in projections:
            item = replace(
                item,
                total_kwh=str(
                    d8(projections[item.global_id].total_generated_kwh)
                ),
            )
        out.append(item)
    return out


def _rank_from_row(row: Any) -> RankRow | None:
    if row is None or row[0] is None or row[4] is None:
        return None
    return RankRow(
        global_id=int(row[0]),
        username=row[1],
        is_vip=bool(row[2]),
        total_kwh=str(d8(row[3])),
        rank=int(row[4]),
    )


async def _try_advisory_xact_lock(db: AsyncSession, key: int) -> bool:
    result = await crud.try_advisory_xact_lock(db, int(key))
    return bool(result.scalar_one_or_none())


async def ensure_ranks_tables(db: AsyncSession) -> None:
    (
        'Compatibility seam: ranking storage is now ``users`` current '
        'fields.'
    )

    await ensure_latest_snapshot(db)


async def ensure_latest_snapshot(
    db: AsyncSession,
    *,
    force_refresh: bool = False,
    max_age_minutes: int = 10,
) -> RankSnapshotMeta:
    (
        'Compatibility seam for internal callers; user reads do not '
        'call it.'
    )

    _ = force_refresh
    _ = max_age_minutes
    meta = await _current_meta(db)
    return meta or RankSnapshotMeta(utcnow(), 0)


async def get_my_plus_top(
    db: AsyncSession,
    *,
    global_id: int,
    limit: int = 100,
    cursor: str | None = None,
    force_refresh: bool = False,
    max_age_minutes: int = 10,
) -> tuple[RankRow | None, list[RankRow], RankSnapshotMeta, str | None]:
    _ = cursor
    _ = force_refresh
    _ = max_age_minutes
    me, top, meta = await get_user_rank_and_top(
        db,
        global_id=int(global_id),
        top_limit=int(limit),
    )
    next_cursor = None
    if top and int(top[-1].rank) < int(meta.total_users):
        last = top[-1]
        next_cursor = encode_cursor(
            {"pos": last.rank, "global_id": last.global_id}
        )
    return me, top, meta, next_cursor


async def list_top_page(
    db: AsyncSession,
    *,
    limit: int = 100,
    cursor: str | None = None,
    force_refresh: bool = False,
    max_age_minutes: int = 10,
    global_read: bool = True,
) -> tuple[list[RankRow], RankSnapshotMeta, str | None]:
    _ = global_read
    _ = force_refresh
    _ = max_age_minutes
    items, next_cursor, meta = await get_leaderboard_page(
        db,
        after_cursor=cursor,
        page_size=int(limit),
        global_read=True,
    )
    return items, meta, next_cursor


__all__ = [
    "RankRow",
    "RankSnapshotMeta",
    "ensure_latest_snapshot",
    "ensure_ranks_tables",
    "get_leaderboard_page",
    "get_my_plus_top",
    "get_user_rank_and_top",
    "get_user_rank_context",
    "list_top_page",
    "rebuild_rank_snapshot",
    "run_hourly_rank_update_if_due",
]
