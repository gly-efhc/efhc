"""Emergency history inventory: read-only, no cleanup authority."""
from datetime import datetime
from typing import Literal

from app.schemas.admin.admin_storage_status_schemas import (
    AdminStorageStatusOut,
    ByteValue,
)
from pydantic import BaseModel, Field

AgeCountState = Literal["exact", "bounded", "unavailable"]


class RetentionHistoryTableOut(BaseModel):
    name: str
    heap_bytes: ByteValue | None
    table_bytes: ByteValue | None
    indexes_bytes: ByteValue | None
    toast_bytes: ByteValue | None
    total_bytes: ByteValue | None
    age_candidate_count: ByteValue | None
    age_count_state: AgeCountState


class AdminRetentionPreviewOut(BaseModel):
    observed_at: datetime
    cutoff_at: datetime
    minimum_age_days: Literal[370]
    age_count_limit: int = Field(ge=1, le=100000)
    cleanup_available: Literal[False]
    safe_eligible_count: Literal["0"]
    safe_eligible_bytes: Literal["0"]
    reason: Literal["archival_contract_required"]
    storage: AdminStorageStatusOut
    tables: list[RetentionHistoryTableOut]
