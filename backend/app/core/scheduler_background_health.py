"""Bounded, non-financial evidence of an actually completed maintenance pass."""
from __future__ import annotations

import re
from datetime import datetime
from uuid import uuid4
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

BackgroundSource = Literal["canonical", "test", "cron"]
BACKGROUND_STATUSES = (
    "background_running", "background_ok", "background_partial",
    "background_idle", "background_error",
)
FINAL_BACKGROUND_STATUSES = BACKGROUND_STATUSES[1:]
JobStatus = Literal["ok", "failed", "skipped", "not_due", "backoff"]


class JobEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    status: JobStatus
    error_code: str | None = Field(
        default=None, pattern=r"^[A-Z][A-Z0-9_]{0,63}$"
    )


class BackgroundPass(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: BackgroundSource
    interval_sec: int = Field(ge=1, le=86400)
    stale_after_sec: int = Field(ge=1, le=86400)
    jobs: list[JobEvidence] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def unique_job_names(self) -> BackgroundPass:
        if len({job.name for job in self.jobs}) != len(self.jobs):
            raise ValueError("duplicate background job")
        if self.stale_after_sec < self.interval_sec:
            raise ValueError("background freshness below interval")
        return self

    def counts(self) -> dict[str, int]:
        counts = dict.fromkeys(
            ["ok", "failed", "skipped", "not_due", "backoff"], 0
        )
        for job in self.jobs:
            counts[job.status] += 1
        return counts

    def pass_status(self) -> str:
        counts = self.counts()
        if counts["failed"] or counts["backoff"]:
            return "partial"
        return "ok" if counts["ok"] else "idle"


def safe_error_code(value: Any) -> str:
    """No free-form worker messages, exceptions or payload in the ledger."""
    if isinstance(value, str):
        if value in {"timeout", "error", "failed", "partial", "timeout_error"}:
            return value.upper()
        if re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", value):
            return value
    return "JOB_FAILED"


def job_evidence(name: str, result: object) -> JobEvidence:
    """Classify a normal return, including the canonical scheduler result."""
    data = result if isinstance(result, Mapping) else {}
    status = data.get("status")
    state = data.get("state")
    if data.get("ok") is False or status in (
        "error", "failed", "partial", "timeout", "timeout_error",
        "unavailable", "unqualified",
    ):
        return JobEvidence(
            name=name, status="failed", error_code=safe_error_code(
                data.get("error_code") or data.get("detail") or status
            ),
        )
    if state == "not_due" or status == "not_due":
        return JobEvidence(name=name, status="not_due")
    if data.get("skipped") is True or status in (
        "skipped", "disabled", "busy", "replay_required",
        "binding_history_busy", "already_attempted", "not_configured",
    ):
        return JobEvidence(name=name, status="skipped")
    if status not in (None, "ok", "complete", "observed", "success"):
        return JobEvidence(
            name=name, status="failed", error_code="RESULT_UNRECOGNIZED"
        )
    return JobEvidence(name=name, status="ok")


def make_background_pass(
    *, source: BackgroundSource, interval_sec: int,
    max_age_sec: int, names: Sequence[str], results: Mapping[str, object],
    backoff: Mapping[str, object] | None = None,
) -> BackgroundPass:
    jobs = []
    for name in names:
        if name in results:
            jobs.append(job_evidence(name, results[name]))
        elif backoff and name in backoff:
            jobs.append(JobEvidence(
                name=name, status="backoff",
                error_code=safe_error_code(backoff[name]),
            ))
        else:
            jobs.append(JobEvidence(name=name, status="not_due"))
    return BackgroundPass(
        source=source, interval_sec=interval_sec,
        stale_after_sec=max(600, interval_sec, max_age_sec), jobs=jobs,
    )


class BackgroundRun(BaseModel):
    """One actual launch, optionally with a known definitive finish."""
    model_config = ConfigDict(extra="forbid", strict=True)
    source: BackgroundSource
    run_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    started_at: datetime
    interval_sec: int = Field(ge=1, le=86400)
    stale_after_sec: int = Field(ge=600, le=86400)
    expected_due_at: datetime | None = None
    launch_delay_sec: float | None = Field(default=None, ge=0)
    late_launch: bool | None = None
    finished_at: datetime | None = None
    next_due_at: datetime | None = None
    summary: BackgroundPass | None = None
    run_error_code: str | None = Field(
        default=None, pattern=r"^[A-Z][A-Z0-9_]{0,63}$"
    )

    @model_validator(mode="after")
    def valid_timing(self) -> BackgroundRun:
        dates = (
            self.started_at, self.expected_due_at,
            self.finished_at, self.next_due_at,
        )
        if any(d.utcoffset() is None for d in dates if d is not None):
            raise ValueError("background requires aware timestamps")
        if self.stale_after_sec < self.interval_sec:
            raise ValueError("background freshness below interval")
        if self.finished_at is not None:
            if self.finished_at < self.started_at:
                raise ValueError("background completed before launch")
            if (self.summary is None) == (self.run_error_code is None):
                raise ValueError("background completion outcome required")
            if self.summary and self.summary.source != self.source:
                raise ValueError("background source mismatch")
        elif self.summary or self.run_error_code or self.next_due_at:
            raise ValueError("background completion not recorded")
        if self.next_due_at is not None and (
            self.finished_at is None or self.next_due_at < self.finished_at
        ):
            raise ValueError("invalid next background schedule")
        if self.source != "canonical" and (
            self.expected_due_at is not None or self.late_launch is not None
            or self.launch_delay_sec is not None
        ):
            raise ValueError("external schedule is not observable")
        if self.source == "cron" and self.next_due_at is not None:
            raise ValueError("external cron deadline is unknown")
        return self

    @property
    def task_name(self) -> str:
        return f"scheduler_background_v1_{self.source}"

    @property
    def journal_status(self) -> str:
        if self.finished_at is None:
            return "background_running"
        if self.run_error_code is not None:
            return "background_error"
        if self.summary is None:
            raise ValueError("background completion outcome required")
        return f"background_{self.summary.pass_status()}"


def new_run(
    source: BackgroundSource, started_at: datetime, *,
    interval_sec: int, max_age_sec: int,
) -> BackgroundRun:
    return BackgroundRun(
        source=source, run_id=uuid4().hex, started_at=started_at,
        interval_sec=interval_sec,
        stale_after_sec=max(600, interval_sec, max_age_sec),
    )


def with_previous_schedule(
    run: BackgroundRun, prior: BackgroundRun | None,
) -> BackgroundRun:
    if (
        run.source != "canonical" or prior is None
        or prior.source != "canonical" or prior.finished_at is None
        or prior.next_due_at is None
    ):
        return run
    delay = (run.started_at - prior.next_due_at).total_seconds()
    age = (run.started_at - prior.finished_at).total_seconds()
    if age < 0:  # Overlapping attempts cannot establish a missed wake.
        return run
    return run.model_copy(update={
        "expected_due_at": prior.next_due_at,
        "launch_delay_sec": max(0.0, round(delay, 2)),
        "late_launch": delay > 0 and age > prior.stale_after_sec,
    })


def finish_run(
    run: BackgroundRun, *, finished_at: datetime,
    next_due_at: datetime | None, summary: BackgroundPass | None = None,
    error_code: str | None = None,
) -> BackgroundRun:
    return BackgroundRun.model_validate({
        **run.model_dump(), "finished_at": finished_at,
        "next_due_at": next_due_at, "summary": summary,
        "run_error_code": safe_error_code(error_code)
        if error_code is not None else None,
    })
