"""Read-only Admin storage observation, separated by actual source."""
from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import system_health_crud as crud
from app.schemas.admin.admin_storage_status_schemas import (
    AdminStorageStatusOut,
    AdminStorageVolumeOut,
    StorageLevel,
    StorageSource,
)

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
    basis_points = occupied * 10000 // (occupied + available)
    level: StorageLevel = (
        "critical" if basis_points >= 9000
        else "warning" if basis_points >= 8000 else "normal"
    )
    return AdminStorageVolumeOut(
        source=source, observed_at=observed_at,
        total_bytes=str(total), occupied_bytes=str(occupied),
        available_bytes=str(available), reserved_bytes=str(reserved),
        usage_basis_points=basis_points, level=level,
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


def _render_volume(now: datetime) -> AdminStorageVolumeOut | None:
    # The observed application filesystem is not Neon database storage.
    try:
        info = os.statvfs("/")
        size = info.f_frsize
        return measure_volume(
            source="render_application", observed_at=now,
            total=info.f_blocks * size,
            occupied=(info.f_blocks - info.f_bfree) * size,
            available=info.f_bavail * size,
            reserved=(info.f_bfree - info.f_bavail) * size,
        )
    except (OSError, ValueError):
        return None


async def read_storage_status(
    db: AsyncSession,
) -> AdminStorageStatusOut:
    database_bytes = None
    try:
        size = await crud.database_size(db)
        if type(size) is int and 0 <= size <= _MAX_BYTES:
            database_bytes = str(size)
    except SQLAlchemyError:
        await db.rollback()

    now = datetime.now(UTC)
    render_application = None
    postgresql_storage = None
    is_render = os.environ.get("RENDER") == "true"
    if is_render:
        render_application = _render_volume(now)
    else:
        raw = _read_metric_bytes()
        if raw is not None:
            postgresql_storage = parse_storage_metric(raw, now=now)
    return AdminStorageStatusOut(
        observed_at=now, database_bytes=database_bytes,
        runtime_kind="render" if is_render else "non_render",
        render_application=render_application,
        postgresql_storage=postgresql_storage,
    )
