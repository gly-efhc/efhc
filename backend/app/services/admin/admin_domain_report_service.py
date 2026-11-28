from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from app.core.utils_core import format_decimal_str
from app.crud.admin import admin_domain_report_crud as crud
from app.schemas.admin.admin_domain_report_schemas import (AdminDomainReportTrendPoint, AdminBankPolicyOut, AdminDomainReportOut, Bucket, Domain)
from sqlalchemy.ext.asyncio import AsyncSession

def _iso(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if value is None:
        return ""
    return str(value)


def _num(value: Any) -> float:
    if value is None:
        return 0.0
    try:
        formatted = format_decimal_str(
            Decimal(str(value)),
            decimals=8,
        )
        return float(cast(str, formatted))
    except Exception:
        try:
            return float(value)
        except Exception:
            return 0.0


def _snapshot(row: Mapping[str, Any] | None) -> dict[str, float]:
    if row is None:
        return {}
    return {str(k): _num(v) for k, v in row.items()}


def _trend(
    rows: list[Mapping[str, Any]],
) -> list[AdminDomainReportTrendPoint]:
    return [
        AdminDomainReportTrendPoint(
            bucket=_iso(row.get("bucket_ts")),
            value=_num(row.get("value")),
        )
        for row in rows
    ]


def _empty(points: list[AdminDomainReportTrendPoint]) -> str | None:
    return None if points else "no_rows_in_selected_range"


async def read_users(db: AsyncSession, *, range_hours: int, bucket: Bucket) -> AdminDomainReportOut:
    row, rows = await crud.read_users(db, range_hours=range_hours, bucket=bucket)
    snapshot = _snapshot(row)
    trend = _trend(rows)
    return AdminDomainReportOut(
        domain="users",
        range_hours=int(range_hours),
        generated_at=datetime.now(UTC).isoformat(),
        snapshot=snapshot,
        trend=trend,
        empty_reason=_empty(trend),
    )


async def read_bank(db: AsyncSession, *, range_hours: int, bucket: Bucket) -> AdminDomainReportOut:
    row, rows = await crud.read_bank(db, range_hours=range_hours, bucket=bucket)
    snapshot = _snapshot(row)
    trend = _trend(rows)
    return AdminDomainReportOut(
        domain="bank",
        range_hours=int(range_hours),
        generated_at=datetime.now(UTC).isoformat(),
        snapshot=snapshot,
        policy=AdminBankPolicyOut(),
        trend=trend,
        empty_reason=_empty(trend),
    )


async def read_panels(db: AsyncSession, *, range_hours: int, bucket: Bucket) -> AdminDomainReportOut:
    row, rows = await crud.read_panels(db, range_hours=range_hours, bucket=bucket)
    snapshot = _snapshot(row)
    trend = _trend(rows)
    return AdminDomainReportOut(
        domain="panels",
        range_hours=int(range_hours),
        generated_at=datetime.now(UTC).isoformat(),
        snapshot=snapshot,
        trend=trend,
        empty_reason=_empty(trend),
    )


async def read_withdrawals(db: AsyncSession, *, range_hours: int, bucket: Bucket) -> AdminDomainReportOut:
    row, rows = await crud.read_withdrawals(db, range_hours=range_hours, bucket=bucket)
    snapshot = _snapshot(row)
    trend = _trend(rows)
    return AdminDomainReportOut(
        domain="withdrawals",
        range_hours=int(range_hours),
        generated_at=datetime.now(UTC).isoformat(),
        snapshot=snapshot,
        trend=trend,
        empty_reason=_empty(trend),
    )


async def read_deposits(db: AsyncSession, *, range_hours: int, bucket: Bucket) -> AdminDomainReportOut:
    row, rows = await crud.read_deposits(db, range_hours=range_hours, bucket=bucket)
    snapshot = _snapshot(row)
    trend = _trend(rows)
    return AdminDomainReportOut(
        domain="deposits",
        range_hours=int(range_hours),
        generated_at=datetime.now(UTC).isoformat(),
        snapshot=snapshot,
        trend=trend,
        empty_reason=_empty(trend),
    )
