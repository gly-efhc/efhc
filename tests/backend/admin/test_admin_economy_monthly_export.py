"""The native economy workbook never fabricates historical metrics."""
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock

import pytest
from openpyxl import load_workbook
from pydantic import ValidationError

from app.schemas.admin.admin_economy_monthly_read_schemas import (
    EconomyClosedMonth,
)
from app.services.admin import admin_economy_monthly_export as export
from app.services.admin import admin_native_log_export as native


MONTH = "2026-12-01"
NOW = datetime(2027, 1, 15, 10, tzinfo=UTC)
D8 = "900719925474099299.12345678"


def _closed():
    fields = {
        key: None
        for key in EconomyClosedMonth.model_fields
        if key not in {
            "month_start", "period_end", "computed_at",
            "external_proof_coverage",
        }
    }
    fields.update(
        month_start=MONTH, period_end="2027-01-01",
        computed_at="2027-01-01T00:00:10+00:00",
        external_proof_coverage="expired_possible",
        gram_paid="0.000000001", gram_legacy_paid="0.00000000",
        usdt_paid="1.234567", receipts_total=D8,
        stock_reserve="-1.00000001",
    )
    return EconomyClosedMonth(**fields)


def _request(**overrides):
    body = dict(
        scope="economy_monthly", format="xlsx",
        rows="all", month_start=MONTH,
    )
    body.update(overrides)
    return native.AdminNativeExportRequest(**body)


@pytest.mark.parametrize("overrides", [
    {"month_start": None}, {"month_start": "2026-12-02"},
    {"month_start": "2026-13-01"}, {"format": "csv"},
    {"global_id": "8000900001"}, {"rows": "100"},
    {"scope": "bank"},
])
def test_monthly_request_rejects_noncanonical_scope(overrides):
    with pytest.raises(ValidationError):
        _request(**overrides)


@pytest.mark.asyncio
async def test_partial_report_uses_completed_utc_days_only(monkeypatch):
    source = {
        key: "0"
        for key in (
            "gram_paid", "gram_legacy", "usdt_paid", "efhc_paid",
            "gram_received", "usdt_received", "efhc_received",
            "receipts_total", "vip_gram", "vip_gram_legacy",
            "vip_usdt", "vip_efhc", "paid_efhc",
            "generation_credited", "bonuses_awarded",
        )
    }
    source.update(
        as_of=NOW, missing_proof_count=0,
        unassigned_confirmation_count=1, receipts_total=D8,
        usdt_invalid_precision=True, vip_usdt_invalid_precision=False,
    )
    read = AsyncMock(return_value=source)
    monkeypatch.setattr(export.report_crud, "read_monthly_economy_source", read)
    report = await export.read_export_month(
        object(), month_start=date(2027, 1, 1), now=NOW,
    )
    assert report.period_end == "2027-01-15"
    assert report.state == "partial"
    assert report.values["receipts_total"] == D8
    assert report.values["usdt_paid"] is None
    assert report.values["stock_reserve"] is None
    assert report.coverage == "expired_possible"
    assert read.await_args.kwargs == {
        "period_start": datetime(2027, 1, 1, tzinfo=UTC),
        "period_end": datetime(2027, 1, 15, tzinfo=UTC),
    }
    with pytest.raises(export.MonthlyEconomyUnavailable):
        await export.read_export_month(
            object(), month_start=date(2027, 1, 1),
            now=datetime(2027, 1, 1, 23, tzinfo=UTC),
        )
    assert read.await_count == 1


@pytest.mark.asyncio
async def test_closed_month_export_uses_archived_projection_and_exact_text(
    monkeypatch,
):
    month = _closed()
    read = AsyncMock(return_value=month)
    monkeypatch.setattr(export.monthly_read, "read_closed_month", read)
    report = await export.read_export_month(
        object(), month_start=date(2026, 12, 1), now=NOW,
    )
    assert report.state == "closed"
    assert report.period_end == month.period_end
    assert read.await_args.kwargs == {"month_start": date(2026, 12, 1)}
    # The normal native workbook writer and ticket preparation path consume
    # exactly this bounded, already-verified projection.
    monkeypatch.setattr(
        export, "read_export_month", AsyncMock(return_value=report),
    )

    class Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_args):
            return None

    monkeypatch.setattr(export, "db_session", Session)
    path, filename, media = await native.build_native_admin_export(_request())
    try:
        assert filename == "EFHC_economy_monthly_2026-12-01.xlsx"
        assert media.endswith(".sheet")
        workbook = load_workbook(path, read_only=True, data_only=False)
        rows = list(workbook.active.values)
        workbook.close()
        values = {row[1]: row[2] for row in rows if row[1]}
        assert values["Всего зачислено"] == D8
        assert values["Резерв Банка на границе периода"] == "-1.00000001"
        assert values["Бонусные обязательства на границе периода"] == "—"
        assert values["Входящие GRAM"] == "0.000000001"
        assert values["До (UTC, не включая)"] == "2027-01-01"
        assert len([r for r in rows if r[0] in export.METRIC_SECTIONS]) == 22
    finally:
        path.unlink(missing_ok=True)
