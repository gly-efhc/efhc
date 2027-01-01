"""On-demand diagnostics; never substitute host metrics for TEST."""
from __future__ import annotations

from datetime import UTC, datetime
import json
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
    if path not in {"/telemetry/runtime", "/telemetry/services"}:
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
