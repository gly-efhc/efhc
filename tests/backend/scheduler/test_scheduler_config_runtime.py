"""Scheduler writer/healthcheck share one settings model and alias precedence."""
import json
from datetime import UTC, datetime, timedelta

import pytest

from app.core.scheduler_config import SchedulerSettings, tasks_lock_retention_days
from app.release import scheduler_healthcheck
from app.services.scheduler_service import SchedulerSettings as CompatibleSettings


@pytest.fixture(autouse=True)
def clear_health_aliases(monkeypatch):
    for name in ("HEALTH_FILE", "SCHEDULER_HEALTH_FILE", "SCHED_HEALTH_FILE",
                 "HEALTH_MAX_AGE_SEC", "SCHEDULER_HEALTH_MAX_AGE_SEC",
                 "SCHED_HEALTH_MAX_AGE_SEC"):
        monkeypatch.delenv(name, raising=False)


def write_health(path, age=0):
    path.write_text(json.dumps({
        "status": "ready",
        "updated_at": (datetime.now(UTC) - timedelta(seconds=age)).isoformat(),
    }), encoding="utf-8")


def test_historical_settings_import_preserves_identity():
    assert CompatibleSettings is SchedulerSettings


@pytest.mark.parametrize("path_env,age_env", [
    ("HEALTH_FILE", "HEALTH_MAX_AGE_SEC"),
    ("SCHEDULER_HEALTH_FILE", "SCHEDULER_HEALTH_MAX_AGE_SEC"),
    ("SCHED_HEALTH_FILE", "SCHED_HEALTH_MAX_AGE_SEC"),
])
def test_healthcheck_reads_same_path_and_age_as_scheduler(monkeypatch, tmp_path, path_env, age_env):
    target = tmp_path / "scheduler.json"
    monkeypatch.setenv(path_env, str(target))
    monkeypatch.setenv(age_env, "60")
    settings = SchedulerSettings()
    assert settings.HEALTH_FILE == str(target)
    assert settings.HEALTH_MAX_AGE_SEC == 60
    write_health(target)
    assert scheduler_healthcheck.main() == 0
    write_health(target, age=120)
    assert scheduler_healthcheck.main() == 1


def test_health_alias_precedence_is_shared(monkeypatch, tmp_path):
    primary = tmp_path / "primary.json"
    monkeypatch.setenv("HEALTH_FILE", str(primary))
    monkeypatch.setenv("SCHEDULER_HEALTH_FILE", str(tmp_path / "secondary.json"))
    monkeypatch.setenv("SCHED_HEALTH_FILE", str(tmp_path / "tertiary.json"))
    monkeypatch.setenv("HEALTH_MAX_AGE_SEC", "60")
    monkeypatch.setenv("SCHEDULER_HEALTH_MAX_AGE_SEC", "900")
    monkeypatch.setenv("SCHED_HEALTH_MAX_AGE_SEC", "900")
    settings = SchedulerSettings()
    assert settings.HEALTH_FILE == str(primary)
    assert settings.HEALTH_MAX_AGE_SEC == 60
    write_health(primary, age=120)
    assert scheduler_healthcheck.main() == 1
    write_health(primary)
    assert scheduler_healthcheck.main() == 0


def test_invalid_scheduler_health_config_fails_closed(monkeypatch):
    monkeypatch.setenv("HEALTH_MAX_AGE_SEC", "0")
    assert scheduler_healthcheck.main() == 1


def test_task_retention_default_and_live_environment_read(monkeypatch):
    monkeypatch.delenv("TASKS_LOCK_RETENTION_DAYS", raising=False)
    assert tasks_lock_retention_days() == 45
    monkeypatch.setenv("TASKS_LOCK_RETENTION_DAYS", "90")
    assert tasks_lock_retention_days() == 90
    monkeypatch.setenv("TASKS_LOCK_RETENTION_DAYS", "invalid")
    with pytest.raises(ValueError):
        tasks_lock_retention_days()


def test_production_scheduler_does_not_register_mass_energy_generation():
    from app.services.scheduler_service import SchedulerService

    service = SchedulerService()
    service.register_defaults()
    assert "generate_energy" not in service.registered_job_names
    assert {"check_vip_nft", "update_ranks", "archive_panels"} <= set(service.registered_job_names)
