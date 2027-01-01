"""On-demand diagnostics; never substitute host metrics for TEST."""
from __future__ import annotations

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

import httpx
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config_core import get_settings
from app.core.runtime_observability import runtime_observability
from app.core.runtime_resources import observe_test_container
from app.crud import system_health_crud as crud
from app.schemas.admin.admin_runtime_diagnostics_schemas import (
    DatabaseRuntimeOut,
    RuntimeResourcesOut,
    RuntimeServiceOut,
    RuntimeServicesOut,
)


async def _host(path: str) -> dict[str, Any] | None:
    # Fixed authenticated Unix-socket broker. No path from the caller.
    if path not in {
        "/telemetry/runtime", "/telemetry/services",
        "/telemetry/backend-image",
    }:
        return None
    try:
        async with httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(
                uds="/run/efhc-storage/backup.sock", retries=0,
            ),
            base_url="http://efhc-storage",
            timeout=httpx.Timeout(5, connect=1),
            trust_env=False, follow_redirects=False,
            headers={"Accept-Encoding": "identity"},
        ) as client:
            async with client.stream("GET", path) as response:
                if response.status_code != 200:
                    return None
                raw = bytearray()
                async for block in response.aiter_bytes(4096):
                    raw.extend(block)
                    if len(raw) > 16384:
                        return None
                data = json.loads(raw)
                return data if isinstance(data, dict) else None
    except (httpx.HTTPError, ValueError):
        return None


def _production() -> bool:
    return get_settings().env_normalized == "prod"


def _packaged_source() -> str:
    # Generated only in the signed RELEASE package, protected in the image.
    marker = Path(__file__).resolve().parents[3] / "EFHC_PACKAGE_SOURCE"
    try:
        parent = marker.parent.stat()
        if parent.st_uid != 0 or parent.st_mode & 0o022:
            return ""
        with os.fdopen(
            os.open(marker, os.O_RDONLY | os.O_NOFOLLOW), "rb",
        ) as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != 0 or info.st_mode & 0o222
                or info.st_size != 41
            ):
                return ""
            raw = stream.read(42)
        if re.fullmatch(rb"[0-9a-f]{40}\n", raw) is None:
            return ""
        return raw[:-1].decode("ascii")
    except (OSError, ValueError):
        return ""


async def read_release_build_identity() -> tuple[str, str]:
    """Source marker plus broker-attested actual image ID, never guessed."""
    if not _production():
        return "", ""
    source = _packaged_source()
    if not source:
        return "", ""
    data = await _host("/telemetry/backend-image")
    if (
        data is None
        or set(data) != {"source_sha", "image_digest"}
        or data["source_sha"] != source
    ):
        return source, ""
    image = data["image_digest"]
    if (
        not isinstance(image, str)
        or re.fullmatch(r"sha256:[0-9a-f]{64}", image) is None
    ):
        return source, ""
    return source, image


async def read_runtime_resources() -> RuntimeResourcesOut:
    if _production():
        data = await _host("/telemetry/runtime")
        try:
            if data is not None:
                result = RuntimeResourcesOut.model_validate(data)
                if result.source == "vps_host":
                    return result
        except ValidationError:
            pass
        return RuntimeResourcesOut(source="vps_host")
    data = await observe_test_container()
    try:
        return RuntimeResourcesOut(
            source="test_cgroup", observed_at=datetime.now(UTC),
            available=bool(data), **data,
        )
    except ValidationError:
        return RuntimeResourcesOut(source="test_cgroup")


async def read_runtime_services() -> RuntimeServicesOut:
    now = datetime.now(UTC)
    metrics = runtime_observability.snapshot()
    uptime = metrics.get("uptime_sec")
    states: list[RuntimeServiceOut] = []
    if _production():
        data = await _host("/telemetry/services")
        if data is not None:
            try:
                candidate = RuntimeServicesOut.model_validate({
                    "source": "vps_host", "observed_at": now,
                    **data,
                })
                if candidate.source == "vps_host":
                    states = candidate.services
            except ValidationError:
                pass
    return RuntimeServicesOut(
        source="vps_host" if _production() else "test_process",
        observed_at=now,
        backend_uptime_sec=(
            uptime if isinstance(uptime, (int, float)) else None
        ),
        services=states,
    )


async def read_database_runtime(db: AsyncSession) -> DatabaseRuntimeOut:
    now = datetime.now(UTC)
    try:
        row = await crud.database_runtime_counts(db)
        return DatabaseRuntimeOut(observed_at=now, **row)
    except (SQLAlchemyError, ValidationError):
        await db.rollback()
        return DatabaseRuntimeOut(observed_at=now)
