"""Bounded Admin diagnostics: measured scope, no raw host/SQL output."""
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Bytes = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,18})$")]
Count = Annotated[int, Field(ge=0, le=2**53-1)]
ServiceName = Literal["backend", "frontend", "scheduler", "db", "proxy"]


class StrictOut(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RuntimeMemoryOut(StrictOut):
    total_bytes: Bytes
    used_bytes: Bytes
    available_bytes: Bytes

    @model_validator(mode="after")
    def coherent_size(self) -> Self:
        total = int(self.total_bytes)
        accounted = int(self.used_bytes) + int(self.available_bytes)
        if not 0 < total == accounted:
            raise ValueError("inconsistent memory observation")
        if total > 2**63 - 1:
            raise ValueError("invalid memory observation")
        return self


class RuntimeResourcesOut(StrictOut):
    source: Literal["vps_host", "test_cgroup"]
    observed_at: datetime | None = None
    available: bool = False
    cpu_cores: float | None = Field(
        default=None, gt=0, le=65536, allow_inf_nan=False,
    )
    cpu_percent: float | None = Field(
        default=None, ge=0, allow_inf_nan=False,
    )
    ram: RuntimeMemoryOut | None = None
    swap: RuntimeMemoryOut | None = None


class RuntimeServiceOut(StrictOut):
    name: ServiceName
    state: Literal[
        "created", "running", "paused", "restarting",
        "removing", "exited", "dead",
    ]
    restart_count: Count
    started_at: datetime | None = None


class RuntimeServicesOut(StrictOut):
    source: Literal["vps_host", "test_process"]
    observed_at: datetime
    backend_uptime_sec: float | None = Field(default=None, ge=0)
    services: list[RuntimeServiceOut] = Field(
        default_factory=list, max_length=5,
    )


class DatabaseRuntimeOut(StrictOut):
    observed_at: datetime
    current_connections: Count | None = None
    max_connections: Count | None = None
    active_queries: Count | None = None
    long_running_queries: Count | None = None
    waiting_locks: Count | None = None
