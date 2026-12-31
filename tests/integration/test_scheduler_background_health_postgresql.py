"""PostgreSQL scheduler evidence only; never executes business work."""
from datetime import UTC, datetime, timedelta

import pytest
from app.core.scheduler_background_health import (
    finish_run, make_background_pass, new_run,
)
from app.crud import system_health_crud as crud
from app.services import scheduler_background_health as service
from sqlalchemy import text


@pytest.mark.asyncio
async def test_journal_start_finish_and_missed_truth(
    db_session, monkeypatch,
):
    monkeypatch.setattr(service, "current_source", lambda: ("canonical", True))
    start = datetime.now(UTC) - timedelta(seconds=1800)
    run = new_run(
        "canonical", start, interval_sec=600, max_age_sec=900,
    )
    await service._store(db_session, run)
    first = await crud.read_latest_background_run(
        db_session, task_name=run.task_name,
    )
    assert first is not None
    open_run = await service.read_background(db_session)
    assert open_run["status"] == "completion_unknown"
    assert open_run["last_heartbeat"] is None
    summary = make_background_pass(
        source="canonical", interval_sec=600, max_age_sec=900,
        names=["network"], results={"network": {"status": "observed"}},
    )
    done = finish_run(
        run, finished_at=start + timedelta(seconds=1),
        next_due_at=start + timedelta(seconds=601), summary=summary,
    )
    await crud.complete_background_launch(
        db_session, row_id=int(first[0]), task_name=run.task_name,
        status=done.journal_status, payload=done.model_dump_json(),
        started_at=start, finished_at=done.finished_at,
    )
    after = await service.read_background(db_session, history_hours=24)
    assert after["status"] == "missed_launch"
    assert after["jobs_ok"] == 1
    assert after["history"]["launches"] == 1
    assert after["history"]["ok"] == 1
    later = new_run(
        "canonical", datetime.now(UTC), interval_sec=600,
        max_age_sec=900,
    )
    await service._store(db_session, later)
    after = await service.read_background(db_session)
    assert after["status"] == "running"
    assert after["last_heartbeat"] == done.finished_at.isoformat()
    assert after["jobs_ok"] == 1


@pytest.mark.asyncio
async def test_provider_evidence_does_not_return_payload(db_session):
    now = datetime.now(UTC)
    await db_session.execute(text(
        "INSERT INTO efhc_core.scheduler_task_log "
        "(task_name, status, payload, executed_at, updated_at, created_at) "
        "VALUES ('ton_sdk_candidate_toncenter', 'observed', "
        "CAST(:payload AS json), :now, :now, :now)"
    ), {
        "payload": '{"kind":"sdk_runtime_pass","network":"mainnet",'
                   '"coverage_proven":true,"operations":0,"secret":"private"}',
        "now": now,
    })
    out = await service.read_network(db_session)
    provider = next(p for p in out["providers"] if p["provider"] == "toncenter")
    assert provider["status"] == "observed"
    assert provider["last_attempt_at"] == now.isoformat()
    assert provider["last_verified_at"] == now.isoformat()
    assert "private" not in str(out)
