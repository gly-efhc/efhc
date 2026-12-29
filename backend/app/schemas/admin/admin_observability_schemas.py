from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Bucket = Literal["hour", "day"]
MetricName = Literal[
    "users_created",
    "panels_created",
    "withdrawals_created",
    "payment_intents_created",
    "efhc_transfer_count",
    "efhc_transfer_amount",
    "efhc_credit_amount",
    "efhc_debit_amount",
]
Severity = Literal["info", "success", "warning", "danger"]


class AdminObservabilitySeriesPoint(BaseModel):
    ts: str
    value: str
    label: str | None = None


class AdminObservabilityTimeseriesOut(BaseModel):
    ok: bool = True
    data_kind: Literal["real_timeseries"] = "real_timeseries"
    synthetic: bool = False
    metric: MetricName
    bucket: Bucket
    range_hours: int
    unit: str
    source: str
    points: list[AdminObservabilitySeriesPoint] = Field(
        default_factory=list
    )
    empty_reason: str | None = None


class AdminObservabilitySummaryMetric(BaseModel):
    key: str
    label: str
    value: str
    unit: str
    source: str
    data_kind: Literal["raw", "derived"] = "raw"


class AdminObservabilitySummaryOut(BaseModel):
    ok: bool = True
    data_kind: Literal["raw", "derived"] = "derived"
    generated_at: str
    source: str = "existing runtime truth tables"
    metrics: list[AdminObservabilitySummaryMetric] = Field(
        default_factory=list
    )


class AdminObservabilityEvent(BaseModel):
    id: str
    type: str
    severity: Severity
    title: str
    description: str | None = None
    ts: str
    route: str | None = None
    source: str


class AdminObservabilityEventsOut(BaseModel):
    ok: bool = False
    data_kind: Literal["disabled_duplicate"] = "disabled_duplicate"
    status: Literal["disabled_duplicate"] = "disabled_duplicate"
    source: str = "compatibility_disabled_duplicate"
    reason: str = (
        "Функция отключена решением цикла 1719: она дублирует "
        "каноническую административную ленту /admin/logs/transfers."
    )
    replacement: str = "/admin/logs/transfers"
    items: list[AdminObservabilityEvent] = Field(default_factory=list)


class AdminObservabilityHealthOut(BaseModel):
    ok: bool = True
    data_kind: Literal["derived"] = "derived"
    generated_at: str
    contracts: list[dict[str, str]] = Field(
        default_factory=list
    )
    safety: dict[str, bool] = Field(default_factory=dict)
    posture: dict[str, str] = Field(default_factory=dict)
    deployment: dict[str, str] = Field(default_factory=dict)
    request_metrics: dict[str, Any] = Field(
        default_factory=dict
    )
    alerts: list[dict[str, Any]] = Field(default_factory=list)
