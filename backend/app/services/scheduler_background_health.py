"""Non-financial start/finish evidence in the existing scheduler journal."""
from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from typing import Any

from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.core.scheduler_background_health import (
    BackgroundPass,
    BackgroundRun,
    BackgroundSource,
    finish_run,
    new_run,
    with_previous_schedule,
)
from app.crud import system_health_crud as crud
from sqlalchemy.ext.asyncio import AsyncSession

logger = get_logger("efhc.scheduler.background_health")
PROVIDERS = ("tonapi", "toncenter")


def _parse(value: Any) -> BackgroundRun | None:
    try:
        raw = value if isinstance(value, str) else json.dumps(value)
        return BackgroundRun.model_validate_json(raw)
    except (TypeError, ValueError):
        return None


async def _store(db: AsyncSession, run: BackgroundRun) -> None:
    await crud.store_background_launch(
        db, task_name=run.task_name, status=run.journal_status,
        payload=run.model_dump_json(), started_at=run.started_at,
        finished_at=run.finished_at,
    )


async def _start(run: BackgroundRun) -> BackgroundRun:
    async with db_session() as db:
        async with db.begin():
            await crud.lock_background_journal(db, task_name=run.task_name)
            existing = await crud.read_background_run_by_id(
                db, task_name=run.task_name, run_id=run.run_id,
            )
            if existing is not None:
                return _parse(existing[2]) or run
            row = await crud.read_latest_background_run(
                db, task_name=run.task_name,
            )
            prior = _parse(row[2]) if row is not None else None
            run = with_previous_schedule(run, prior)
            await _store(db, run)
        return run


async def begin_background_run(
    source: BackgroundSource, *, started_at: datetime,
    interval_sec: int, max_age_sec: int,
) -> BackgroundRun:
    """Record a real launch; never update the previous completion."""
    run = new_run(
        source, started_at, interval_sec=interval_sec,
        max_age_sec=max_age_sec,
    )
    try:
        return await asyncio.wait_for(_start(run), timeout=5.0)
    except Exception as exc:
        logger.warning(
            "Background launch persistence failed: %s", type(exc).__name__
        )
        # Same run_id is used at finish to resolve an uncertain commit.
        return run


async def _finish(
    run: BackgroundRun, *, finished_at: datetime,
    next_due_at: datetime | None, summary: BackgroundPass | None,
    error_code: str | None,
) -> None:
    async with db_session() as db:
        async with db.begin():
            await crud.lock_background_journal(db, task_name=run.task_name)
            existing = await crud.read_background_run_by_id(
                db, task_name=run.task_name, run_id=run.run_id,
            )
            if existing is not None:
                if existing[1] != "background_running":
                    return
                run = _parse(existing[2]) or run
            done = finish_run(
                run, finished_at=finished_at, next_due_at=next_due_at,
                summary=summary, error_code=error_code,
            )
            if existing is None:
                # The first telemetry write failed, but actual times
                # remain known. Persist one definitive row, not two.
                await _store(db, done)
            else:
                await crud.complete_background_launch(
                    db, row_id=int(existing[0]), task_name=run.task_name,
                    status=done.journal_status,
                    payload=done.model_dump_json(),
                    started_at=done.started_at, finished_at=finished_at,
                )


async def finish_background_run(
    run: BackgroundRun, *, finished_at: datetime,
    next_due_at: datetime | None, summary: BackgroundPass | None = None,
    error_code: str | None = None,
) -> None:
    """Never cancel or repeat a completed business operation for evidence."""
    try:
        await asyncio.wait_for(_finish(
            run, finished_at=finished_at, next_due_at=next_due_at,
            summary=summary, error_code=error_code,
        ), timeout=5.0)
    except Exception as exc:
        logger.warning(
            "Background finish persistence failed: %s", type(exc).__name__
        )


def current_source() -> tuple[BackgroundSource, bool]:
    settings = get_settings()
    if os.getenv("EFHC_DEMO_ENABLED", "").strip().lower() in {
        "1", "true", "yes", "on",
    }:
        return "test", False
    if getattr(settings, "SERVERLESS", False):
        return "cron", False
    return "canonical", os.getenv("SCHEDULER_ENABLED", "true").lower() not in {
        "0", "false", "no",
    }


def unknown_background() -> dict[str, Any]:
    return {
        "ok": None, "status": "unknown", "source": None,
        "expected_continuous": None, "last_started_at": None,
        "last_heartbeat": None, "heartbeat_age_sec": None,
        "next_due_at": None, "interval_sec": None,
        "stale_after_sec": None, "missed_launch": None,
        "last_pass_status": None, "run_error_code": None,
        "jobs_total": None, "jobs_ok": None, "jobs_failed": None,
        "jobs_skipped": None, "jobs_not_due": None,
        "jobs_backoff": None, "jobs": None, "history": None,
    }


def _summary(out: dict[str, Any], done: BackgroundRun) -> None:
    out["last_heartbeat"] = _stamp(done.finished_at)
    out["last_pass_status"] = done.journal_status.removeprefix("background_")
    out["run_error_code"] = done.run_error_code
    if done.summary is None:
        return
    counts = done.summary.counts()
    out.update({
        "jobs_total": len(done.summary.jobs),
        "jobs_ok": counts["ok"], "jobs_failed": counts["failed"],
        "jobs_skipped": counts["skipped"],
        "jobs_not_due": counts["not_due"], "jobs_backoff": counts["backoff"],
        "jobs": [item.model_dump() for item in done.summary.jobs],
    })


def _history_entry(run: BackgroundRun, status: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "started_at": _stamp(run.started_at),
        "finished_at": _stamp(run.finished_at),
        "status": status.removeprefix("background_"),
        "late_launch": run.late_launch,
        "launch_delay_sec": run.launch_delay_sec,
        "run_error_code": run.run_error_code,
    }
    if run.summary is not None:
        result["counts"] = run.summary.counts()
        result["jobs"] = [item.model_dump() for item in run.summary.jobs]
    return result


async def read_background(
    db: AsyncSession, *, history_hours: int | None = None,
) -> dict[str, Any]:
    source, expected = current_source()
    task = f"scheduler_background_v1_{source}"
    out = unknown_background()
    out.update({"source": source, "expected_continuous": expected})
    row = await crud.read_latest_background_run(db, task_name=task)
    latest = _parse(row[2]) if row is not None else None
    completed = await crud.read_latest_background_run(
        db, task_name=task, completed=True,
    )
    done = _parse(completed[2]) if completed is not None else None
    if done and done.source == source:
        _summary(out, done)
    if latest and latest.source == source and row:
        now = row[5]
        age = (now - latest.started_at).total_seconds()
        heartbeat_age = (
            (now - done.finished_at).total_seconds()
            if done and done.finished_at is not None else None
        )
        out.update({
            "last_started_at": _stamp(latest.started_at),
            "next_due_at": _stamp(latest.next_due_at),
            "interval_sec": latest.interval_sec,
            "stale_after_sec": latest.stale_after_sec,
            "heartbeat_age_sec": round(heartbeat_age, 2)
            if heartbeat_age is not None and heartbeat_age >= 0 else None,
        })
        if source == "canonical" and not expected:
            out["status"] = "disabled"
        elif age < 0 or heartbeat_age is not None and heartbeat_age < 0:
            pass  # A future timestamp is not valid liveness evidence.
        elif latest.finished_at is None:
            out["status"] = (
                "completion_unknown" if age > latest.stale_after_sec
                else "running"
            )
            out["missed_launch"] = False if expected else None
        elif expected and latest.next_due_at is not None and (
            now > latest.next_due_at
            and (now - latest.finished_at).total_seconds()
            > latest.stale_after_sec
        ):
            out.update({
                "ok": False, "status": "missed_launch",
                "missed_launch": True,
            })
        elif not expected and (
            (now - latest.finished_at).total_seconds()
            > latest.stale_after_sec
        ):
            out["status"] = "last_recorded"
        else:
            state = latest.journal_status.removeprefix("background_")
            out.update({
                "ok": state in {"ok", "idle"}, "status": state,
                "missed_launch": False if expected else None,
            })
    elif source == "canonical" and not expected:
        out["status"] = "disabled"
    if history_hours is not None:
        if history_hours not in (24, 168, 720):
            raise ValueError("invalid background history period")
        counts, recent = await crud.read_background_history(
            db, task_name=task, hours=history_hours,
        )
        details = []
        for item in recent:
            run = _parse(item[1])
            if run and run.source == source:
                details.append(_history_entry(run, str(item[0])))
        out["history"] = {
            "hours": history_hours, "launches": int(counts[0]),
            "ok": int(counts[1]), "partial": int(counts[2]),
            "idle": int(counts[3]), "errors": int(counts[4]),
            "open_or_unconfirmed": int(counts[5]),
            "late_launches": int(counts[6]) if expected else None,
            "recent_attention": details, "detail_limit": 20,
        }
    return out


def unknown_network() -> dict[str, Any]:
    return {
        "providers": [
            {
                "provider": provider, "status": "unknown",
                "last_attempt_at": None, "last_verified_at": None,
            }
            for provider in PROVIDERS
        ],
        "vip_collection": None,
    }


def _stamp(value: Any) -> str | None:
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(UTC).isoformat()
    return None


async def read_network(db: AsyncSession) -> dict[str, Any]:
    # Only status and timestamps from provider-owned runtime evidence.
    # Zero operations is a fully valid observed coverage result.
    out = unknown_network()
    rows = await crud.read_provider_collection_health(db)
    by_name = {str(row[0]): row for row in rows}
    for entry in out["providers"]:
        row = by_name.get("ton_sdk_candidate_" + entry["provider"])
        if row is None:
            continue
        entry.update({
            "status": "observed"
            if row[1] == "observed" and row[3] is True else "partial",
            "last_attempt_at": _stamp(row[2]),
            "last_verified_at": _stamp(row[4]),
        })
    # TEST NFT snapshot uses TonCenter independently of financial watchers.
    raw = await crud.read_vip_collection_cursor(db)
    if raw is not None:
        try:
            value = json.loads(raw)
            observed = value.get("observed_through")
            if (
                value.get("kind") == "observation_only"
                and value.get("event_feed_checked") is True
                and type(observed) is int and observed >= 0
            ):
                snapshot_at = datetime.fromisoformat(value["snapshot_at"])
                if snapshot_at.utcoffset() is not None:
                    out["vip_collection"] = {
                        "provider": "toncenter",
                        "snapshot_at": _stamp(snapshot_at),
                        "observed_through": _stamp(
                            datetime.fromtimestamp(observed, UTC)
                        ),
                    }
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
            pass
    return out
