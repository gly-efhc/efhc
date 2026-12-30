"""Fail closed; age and storage sizes do not establish eligibility."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.crud.admin import admin_retention_preview_crud as crud
from app.schemas.admin.admin_retention_preview_schemas import (
    AdminRetentionPreviewOut,
    AgeCountState,
    RetentionHistoryTableOut,
)
from app.services.admin.admin_storage_status_service import (
    read_storage_status,
)
from app.services.financial_retention_foundation_service import (
    SIMPLE_FINANCIAL_HISTORY_TABLES,
    financial_history_delete_cutoff,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

if crud.TABLE_NAMES != SIMPLE_FINANCIAL_HISTORY_TABLES:
    raise RuntimeError("ADMIN_RETENTION_SCOPE_MISMATCH")

_SIZE_KEYS = (
    "heap_bytes", "table_bytes", "indexes_bytes",
    "toast_bytes", "total_bytes",
)


def _size_fields(row: dict[str, Any]) -> dict[str, str | None]:
    values = [row.get(key) for key in _SIZE_KEYS]
    if any(
        type(value) is not int or not 0 <= value <= 2**63 - 1
        for value in values
    ):
        return dict.fromkeys(_SIZE_KEYS)
    heap, table, indexes, toast, total = values
    # Catalog sizes can change concurrently. Do not represent an
    # inconsistent observation as a precise, additive measurement.
    if heap > table or toast > table or table + indexes != total:
        return dict.fromkeys(_SIZE_KEYS)
    return {
        key: str(value)
        for key, value in zip(_SIZE_KEYS, values, strict=True)
    }


def _age_field(value: object) -> tuple[str | None, AgeCountState]:
    if type(value) is not int or value < 0:
        return None, "unavailable"
    if value > crud.AGE_COUNT_LIMIT:
        return None, "bounded"
    return str(value), "exact"


async def read_preview(db: AsyncSession) -> AdminRetentionPreviewOut:
    storage = await read_storage_status(db)
    now = datetime.now(UTC)
    cutoff = financial_history_delete_cutoff(now)
    try:
        sizes = {
            row["name"]: row
            for row in await crud.read_relation_sizes(db)
        }
    except SQLAlchemyError:
        sizes = {}
    try:
        counts = {
            row["name"]: row.get("age_count")
            for row in await crud.read_age_counts(db, cutoff=cutoff)
        }
    except SQLAlchemyError:
        counts = {}
    tables = []
    for name in crud.TABLE_NAMES:
        count, state = _age_field(counts.get(name))
        values = _size_fields(sizes.get(name, {}))
        tables.append(RetentionHistoryTableOut(
            name=name,
            heap_bytes=values["heap_bytes"],
            table_bytes=values["table_bytes"],
            indexes_bytes=values["indexes_bytes"],
            toast_bytes=values["toast_bytes"],
            total_bytes=values["total_bytes"],
            age_candidate_count=count,
            age_count_state=state,
        ))
    return AdminRetentionPreviewOut(
        observed_at=now, cutoff_at=cutoff, minimum_age_days=370,
        age_count_limit=crud.AGE_COUNT_LIMIT,
        cleanup_available=False, safe_eligible_count="0",
        safe_eligible_bytes="0", reason="archival_contract_required",
        storage=storage, tables=tables,
    )
