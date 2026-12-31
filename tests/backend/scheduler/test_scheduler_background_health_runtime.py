from datetime import UTC, datetime, timedelta

from app.core.scheduler_background_health import (
    finish_run,
    make_background_pass,
    new_run,
    with_previous_schedule,
)


def test_real_run_evidence_does_not_leak_result_payload():
    start = datetime.now(UTC)
    run = new_run("canonical", start, interval_sec=600, max_age_sec=120)
    summary = make_background_pass(
        source="canonical", interval_sec=600, max_age_sec=120,
        names=["a", "b", "c", "d", "e"],
        results={
            "a": {"status": "observed", "transactions": 0},
            "b": {"status": "error", "detail": "wallet-secret"},
            "c": {"state": "not_due"},
            "d": {"status": "disabled"},
        },
        backoff={"e": "TIMEOUT"},
    )
    assert run.finished_at is None
    assert run.stale_after_sec == 600
    assert summary.counts() == {
        "ok": 1, "failed": 1, "skipped": 1, "not_due": 1, "backoff": 1,
    }
    done = finish_run(
        run, finished_at=start + timedelta(seconds=1),
        next_due_at=start + timedelta(seconds=601), summary=summary,
    )
    assert done.journal_status == "background_partial"
    assert "wallet-secret" not in done.model_dump_json()
    early = new_run(
        "canonical", start + timedelta(seconds=601),
        interval_sec=600, max_age_sec=120,
    )
    assert with_previous_schedule(early, done).late_launch is False
    late = new_run(
        "canonical", start + timedelta(seconds=602),
        interval_sec=600, max_age_sec=120,
    )
    assert with_previous_schedule(late, done).late_launch is True
    test_run = new_run("test", start, interval_sec=600, max_age_sec=600)
    assert with_previous_schedule(test_run, done).late_launch is None
