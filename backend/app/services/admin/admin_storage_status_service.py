"""Read-only Admin storage observation, separated by actual source."""
from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database_core import db_session
from app.crud import system_health_crud as crud
from app.schemas.admin.admin_storage_status_schemas import (
    AdminStorageQuotaOut,
    AdminStorageStatusOut,
    AdminStorageVolumeOut,
    DatabaseGrowthOut,
    StorageLevel,
    StorageSource,
)
from app.services.admin import neon_test_quota_adapter as neon_quota

_MAX_BYTES = 2**63 - 1
_MAX_FILE_BYTES = 4096
_METRIC_DIRECTORY = "/run/efhc-storage"
_METRIC_NAME = "status.json"
_METRIC_KEYS = frozenset({
    "schema", "source", "observed_at", "total_bytes",
    "occupied_bytes", "available_bytes", "reserved_bytes",
})


def measure_volume(
    *,
    source: StorageSource,
    observed_at: datetime,
    total: int,
    occupied: int,
    available: int,
    reserved: int,
) -> AdminStorageVolumeOut:
    values = (total, occupied, available, reserved)
    if (
        any(type(value) is not int or not 0 <= value <= _MAX_BYTES
            for value in values)
        or total == 0
        or occupied + available + reserved != total
        or occupied + available == 0
    ):
        raise ValueError("ADMIN_STORAGE_VOLUME_INVALID")
    return AdminStorageVolumeOut(
        source=source, observed_at=observed_at,
        total_bytes=str(total), occupied_bytes=str(occupied),
        available_bytes=str(available), reserved_bytes=str(reserved),
    )


def _unique_json_object(
    pairs: list[tuple[str, object]],
) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("ADMIN_STORAGE_DUPLICATE_FIELD")
        result[key] = value
    return result


def parse_storage_metric(
    raw: bytes, *, now: datetime
) -> AdminStorageVolumeOut | None:
    if not raw or len(raw) > _MAX_FILE_BYTES:
        return None
    try:
        value = json.loads(raw, object_pairs_hook=_unique_json_object)
        if (
            not isinstance(value, dict)
            or frozenset(value) != _METRIC_KEYS
            or value["schema"] != "efhc_storage_status"
            or value["source"] != "postgresql_volume"
            or not isinstance(value["observed_at"], str)
        ):
            return None
        observed_at = datetime.fromisoformat(value["observed_at"])
        if (
            observed_at.utcoffset() != timedelta(0)
            or observed_at > now
            or now - observed_at > timedelta(minutes=5)
        ):
            return None
        return measure_volume(
            source="postgresql_volume", observed_at=observed_at,
            total=value["total_bytes"],
            occupied=value["occupied_bytes"],
            available=value["available_bytes"],
            reserved=value["reserved_bytes"],
        )
    except (ValueError, TypeError, OverflowError):
        return None


def _read_metric_bytes() -> bytes | None:
    # No arbitrary path and no mounted database files. The SFX launcher
    # may mount only this root-owned metric directory read-only.
    if not hasattr(os, "O_NOFOLLOW"):
        return None
    try:
        directory = os.open(
            _METRIC_DIRECTORY,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
        )
        try:
            directory_info = os.fstat(directory)
            if (
                directory_info.st_uid != 0
                or directory_info.st_mode & 0o022
            ):
                return None
            handle = os.open(
                _METRIC_NAME,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
            try:
                info = os.fstat(handle)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != 0 or info.st_mode & 0o022
                    or not 0 < info.st_size <= _MAX_FILE_BYTES
                ):
                    return None
                with os.fdopen(os.dup(handle), "rb") as stream:
                    return stream.read(_MAX_FILE_BYTES + 1)
            finally:
                os.close(handle)
        finally:
            os.close(directory)
    except OSError:
        return None


def _application_volume(now: datetime) -> AdminStorageVolumeOut | None:
    # Measure the actual filesystem containing this application, not
    # the root filesystem by assumption and not the physical host.
    try:
        info = os.statvfs(Path(__file__).resolve())
        size = info.f_frsize
        return measure_volume(
            source="application_filesystem", observed_at=now,
            total=info.f_blocks * size,
            occupied=(info.f_blocks - info.f_bfree) * size,
            available=info.f_bavail * size,
            reserved=(info.f_bfree - info.f_bavail) * size,
        )
    except (OSError, ValueError):
        return None


# Existing app_settings is the durable scheduler-state authority.
# At most 745 rotating hourly observations (31 days + one hour).
# No new table, no new worker, no deletion of unrelated records.
_RING_SIZE = 745
_HOUR_SECONDS = 3600
_DAY_SECONDS = 86400
_WINDOWS = (24, 7 * 24, 30 * 24)
_MAX_SAFE_DAYS = 2**53 - 1
_SAMPLE_PREFIX = "scheduler.storage.db_size.hour."
_next_due_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class SizeObservation:
    observed_at: datetime
    database_bytes: int


def _hour(moment: datetime) -> int:
    return int(moment.timestamp()) // _HOUR_SECONDS


def _sample_key(hour: int) -> str:
    return f"{_SAMPLE_PREFIX}{hour % _RING_SIZE}"


def _parse_observation(
    key: str, raw: str,
) -> SizeObservation | None:
    try:
        value = json.loads(raw, object_pairs_hook=_unique_json_object)
        if (
            not isinstance(value, dict)
            or set(value) != {"observed_at", "database_bytes"}
            or not isinstance(value["observed_at"], str)
            or type(value["database_bytes"]) is not int
            or not 0 <= value["database_bytes"] <= _MAX_BYTES
        ):
            return None
        moment = datetime.fromisoformat(value["observed_at"])
        if (
            moment.utcoffset() != timedelta(0)
            or _sample_key(_hour(moment)) != key
        ):
            return None
        return SizeObservation(moment, value["database_bytes"])
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def is_due(now: datetime) -> bool:
    return _next_due_at is None or now >= _next_due_at


async def observe_database_size(
    db: AsyncSession, *, now: datetime,
) -> int | None:
    # Serialize across scheduler replicas before looking at the slot.
    # The caller owns the transaction and commits only a valid sample.
    if not await crud.try_storage_observation_lock(db):
        return None
    hour = _hour(now)
    key = _sample_key(hour)
    existing = await crud.read_storage_observations(db, [key])
    previous = _parse_observation(key, existing.get(key, ""))
    if previous is not None and _hour(previous.observed_at) == hour:
        return hour if previous.observed_at <= now else None
    size = await crud.database_size(db)
    observed_at = datetime.now(UTC)
    if _hour(observed_at) != hour:
        # A measurement crossing the slot boundary is not backdated.
        return None
    if type(size) is not int or not 0 <= size <= _MAX_BYTES:
        raise ValueError("ADMIN_STORAGE_DATABASE_SIZE_INVALID")
    await crud.store_storage_observation(
        db, key=key, value=json.dumps({
            "observed_at": observed_at.isoformat(),
            "database_bytes": size,
        }, separators=(",", ":")),
    )
    return hour


async def observe_test_quota(
    db: AsyncSession, *, now: datetime,
) -> None:
    key = neon_quota.configured_key()
    if key is None:
        return
    # Same transaction advisory lock is already held by observer.
    cached = await crud.read_storage_observations(
        db, [neon_quota.QUOTA_KEY],
    )
    raw = cached.get(neon_quota.QUOTA_KEY, "")
    try:
        previous = json.loads(raw)
        last = datetime.fromisoformat(previous["attempted_at"])
        if (
            last.utcoffset() == timedelta(0)
            and _hour(last) == _hour(now)
        ):
            return
    except (ValueError, TypeError, KeyError):
        pass
    sample = await neon_quota.fetch_quota(key)
    await crud.store_storage_observation(
        db, key=neon_quota.QUOTA_KEY, value=json.dumps({
            "attempted_at": datetime.now(UTC).isoformat(),
            "sample": sample.model_dump_json() if sample else None,
        }, separators=(",", ":")),
    )


async def _read_test_quota(
    db: AsyncSession, *, now: datetime,
) -> AdminStorageQuotaOut | None:
    if neon_quota.configured_key() is None:
        return None
    try:
        rows = await crud.read_storage_observations(
            db, [neon_quota.QUOTA_KEY],
        )
        cached = json.loads(rows.get(neon_quota.QUOTA_KEY, ""))
        raw = cached["sample"]
        if not isinstance(raw, str):
            return None
        return neon_quota.read_cached_quota(raw, now=now)
    except SQLAlchemyError:
        await db.rollback()
        return None
    except (ValueError, TypeError, KeyError):
        return None


async def run_once() -> dict[str, Any]:
    global _next_due_at
    now = datetime.now(UTC)
    if not is_due(now):
        return {"status": "skipped", "reason": "not_due"}
    async with db_session() as db:
        async with db.begin():
            sampled = await observe_database_size(db, now=now)
            if sampled is not None:
                await observe_test_quota(db, now=now)
    if sampled is None:
        return {"status": "skipped", "reason": "observation_deferred"}
    _next_due_at = datetime.fromtimestamp(
        (sampled + 1) * _HOUR_SECONDS, UTC,
    )
    return {"status": "ok"}


async def _read_history(
    db: AsyncSession, *, observed_at: datetime,
) -> list[SizeObservation]:
    # Nine indexed keys (three adjacent hours per target) rather than
    # scanning an expanding journal or fetching all ring slots.
    keys = sorted({
        _sample_key(
            _hour(observed_at - timedelta(hours=window)) + shift
        )
        for window in _WINDOWS for shift in (-1, 0, 1)
    })
    rows = await crud.read_storage_observations(db, keys)
    return [
        observation for key, raw in rows.items()
        if (observation := _parse_observation(key, raw)) is not None
    ]


def observed_growth(
    current: SizeObservation, history: list[SizeObservation],
    *, hours: int,
) -> DatabaseGrowthOut | None:
    target = current.observed_at - timedelta(hours=hours)
    candidates = [
        sample for sample in history
        if sample.observed_at < current.observed_at
        and abs(sample.observed_at - target) <= timedelta(hours=1)
    ]
    if not candidates:
        return None
    prior = min(
        candidates,
        key=lambda sample: (
            abs(sample.observed_at - target), sample.observed_at,
        ),
    )
    elapsed = int(
        (current.observed_at - prior.observed_at).total_seconds()
    )
    if elapsed <= 0:
        return None
    return DatabaseGrowthOut(
        delta_bytes=str(current.database_bytes - prior.database_bytes),
        from_observed_at=prior.observed_at,
        to_observed_at=current.observed_at,
        elapsed_seconds=elapsed,
    )


def database_capacity(
    database_bytes: int | None,
    storage: AdminStorageVolumeOut | None,
    quota: AdminStorageQuotaOut | None = None,
) -> tuple[int | None, int | None, StorageLevel | None]:
    if (
        type(database_bytes) is not int
        or not 0 <= database_bytes <= _MAX_BYTES
    ):
        return None, None, None
    # All database storage must fit on the trusted measured filesystem.
    # Inconsistent/multi-volume observations cannot establish capacity.
    if storage is not None and storage.source == "postgresql_volume":
        occupied = int(storage.occupied_bytes)
        available = int(storage.available_bytes)
    elif quota is not None and quota.source == "neon_branch_quota":
        occupied = int(quota.logical_size_bytes)
        available = int(quota.available_bytes)
    else:
        return None, None, None
    capacity = database_bytes + available
    if (
        database_bytes > occupied or not 0 < capacity <= _MAX_BYTES
    ):
        return None, None, None
    basis_points = database_bytes * 10000 // capacity
    level: StorageLevel = (
        "critical" if basis_points >= 9000
        else "warning" if basis_points >= 8000 else "normal"
    )
    return capacity, basis_points, level


def average_daily_growth(
    growth: DatabaseGrowthOut | None,
) -> int | None:
    if growth is None:
        return None
    delta = int(growth.delta_bytes)
    magnitude = abs(delta) * _DAY_SECONDS // growth.elapsed_seconds
    return -magnitude if delta < 0 else magnitude


def forecast_days(
    database_bytes: int | None, capacity: int | None,
    growth: DatabaseGrowthOut | None, *, threshold: int,
) -> int | None:
    if database_bytes is None or capacity is None or growth is None:
        return None
    delta = int(growth.delta_bytes)
    if delta <= 0:
        return None
    # Exact rational ceil of remaining bytes / observed bytes per day.
    # No rounding of growth or capacity before the forecast.
    numerator = max(0, threshold * capacity - 100 * database_bytes)
    numerator *= growth.elapsed_seconds
    denominator = 100 * delta * _DAY_SECONDS
    days = (numerator + denominator - 1) // denominator
    return days if days <= _MAX_SAFE_DAYS else None


async def read_storage_status(
    db: AsyncSession,
) -> AdminStorageStatusOut:
    database_bytes: int | None = None
    try:
        size = await crud.database_size(db)
        if type(size) is int and 0 <= size <= _MAX_BYTES:
            database_bytes = size
    except SQLAlchemyError:
        await db.rollback()

    now = datetime.now(UTC)
    application_storage = _application_volume(now)
    raw = _read_metric_bytes()
    postgresql_storage = (
        parse_storage_metric(raw, now=now) if raw is not None else None
    )
    quota = (
        await _read_test_quota(db, now=now)
        if postgresql_storage is None else None
    )
    capacity, basis_points, level = database_capacity(
        database_bytes, postgresql_storage, quota
    )
    growth_24h: DatabaseGrowthOut | None = None
    growth_7d: DatabaseGrowthOut | None = None
    growth_30d: DatabaseGrowthOut | None = None
    if database_bytes is not None:
        try:
            history = await _read_history(db, observed_at=now)
        except SQLAlchemyError:
            await db.rollback()
            history = []
        current = SizeObservation(now, database_bytes)
        growth_24h, growth_7d, growth_30d = (
            observed_growth(current, history, hours=window)
            for window in _WINDOWS
        )
    longest = growth_30d or growth_7d or growth_24h
    average = average_daily_growth(longest)
    return AdminStorageStatusOut(
        observed_at=now,
        database_bytes=(
            str(database_bytes) if database_bytes is not None else None
        ),
        application_storage=application_storage,
        postgresql_storage=postgresql_storage,
        database_quota=quota,
        database_storage_relation=(
            "local" if postgresql_storage is not None
            else "external" if quota is not None else "unknown"
        ),
        database_capacity_source=(
            None if capacity is None else
            "postgresql_volume" if postgresql_storage is not None
            else "neon_branch_quota"
        ),
        database_capacity_bytes=(
            str(capacity) if capacity is not None else None
        ),
        database_usage_basis_points=basis_points,
        database_level=level,
        growth_24h=growth_24h, growth_7d=growth_7d,
        growth_30d=growth_30d,
        average_daily_growth_bytes=(
            str(average) if average is not None else None
        ),
        forecast_to_80_days=forecast_days(
            database_bytes, capacity, longest, threshold=80,
        ),
        forecast_to_90_days=forecast_days(
            database_bytes, capacity, longest, threshold=90,
        ),
    )
