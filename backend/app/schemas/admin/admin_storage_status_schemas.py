"""Exact read-only storage observations; no filesystem paths."""
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

StorageSource = Literal["application_filesystem", "postgresql_volume"]
StorageLevel = Literal["normal", "warning", "critical"]
_BYTES_PATTERN = r"^(0|[1-9][0-9]{0,18})$"
_SIGNED_BYTES_PATTERN = r"^(0|-?[1-9][0-9]{0,18})$"
ByteValue = Annotated[str, Field(pattern=_BYTES_PATTERN)]
SignedByteValue = Annotated[str, Field(pattern=_SIGNED_BYTES_PATTERN)]


class AdminStorageVolumeOut(BaseModel):
    source: StorageSource
    observed_at: datetime
    total_bytes: ByteValue
    occupied_bytes: ByteValue
    available_bytes: ByteValue
    reserved_bytes: ByteValue


class DatabaseGrowthOut(BaseModel):
    delta_bytes: SignedByteValue
    from_observed_at: datetime
    to_observed_at: datetime
    elapsed_seconds: int = Field(gt=0)


class AdminStorageQuotaOut(BaseModel):
    source: Literal["neon_branch_quota"]
    observed_at: datetime
    limit_bytes: ByteValue
    logical_size_bytes: ByteValue
    available_bytes: ByteValue


class AdminStorageStatusOut(BaseModel):
    observed_at: datetime
    database_bytes: ByteValue | None
    application_storage: AdminStorageVolumeOut | None
    postgresql_storage: AdminStorageVolumeOut | None
    database_quota: AdminStorageQuotaOut | None
    database_storage_relation: Literal["local", "external", "unknown"]
    database_capacity_source: Literal[
        "postgresql_volume", "neon_branch_quota"
    ] | None
    database_capacity_bytes: ByteValue | None
    database_usage_basis_points: Annotated[int, Field(
        ge=0, le=10000
    )] | None
    database_level: StorageLevel | None
    growth_24h: DatabaseGrowthOut | None
    growth_7d: DatabaseGrowthOut | None
    growth_30d: DatabaseGrowthOut | None
    average_daily_growth_bytes: SignedByteValue | None
    forecast_to_80_days: Annotated[int, Field(ge=0, le=2**53-1)] | None
    forecast_to_90_days: Annotated[int, Field(ge=0, le=2**53-1)] | None
