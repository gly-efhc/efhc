"""Exact read-only storage metrics; no filesystem paths or secrets."""
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field


StorageSource = Literal["render_application", "postgresql_volume"]
StorageLevel = Literal["normal", "warning", "critical"]
_BYTES_PATTERN = r"^(0|[1-9][0-9]{0,18})$"
ByteValue = Annotated[str, Field(pattern=_BYTES_PATTERN)]


class AdminStorageVolumeOut(BaseModel):
    source: StorageSource
    observed_at: datetime
    total_bytes: ByteValue
    occupied_bytes: ByteValue
    available_bytes: ByteValue
    reserved_bytes: ByteValue
    usage_basis_points: int = Field(ge=0, le=10000)
    level: StorageLevel


class AdminStorageStatusOut(BaseModel):
    observed_at: datetime
    runtime_kind: Literal["render", "non_render"]
    database_bytes: ByteValue | None
    render_application: AdminStorageVolumeOut | None
    postgresql_storage: AdminStorageVolumeOut | None
