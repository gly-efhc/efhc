(
    'Canonical scheduler runtime configuration, independent of the '
    'worker service.'
)

from __future__ import annotations

import os
import re
from datetime import UTC, datetime

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SchedulerSettings(BaseSettings):
    """Настройки планировщика (через env).

    Поддерживаются два имени переменной окружения на ключ:
    базовое и с префиксом SCHED_. Это удобно для Vercel.

    Пример:
      • SERVERLESS=true
      • TASK_TIMEOUT_SEC=8 или SCHED_TASK_TIMEOUT_SEC=8
      • MAX_PARALLEL_TASKS=2 или SCHED_MAX_PARALLEL_TASKS=2
      • INTERVAL_SEC=600 или SCHED_INTERVAL_SEC=600

    Примечание:
      • env_prefix='SCHED_' не используем намеренно.
        Читаем оба варианта через validation_alias.
    """

    SERVERLESS: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "SERVERLESS",
            "SCHED_SERVERLESS",
        ),
    )

    INTERVAL_SEC: int = Field(
        default=600,
        ge=1,
        le=86400,
        validation_alias=AliasChoices(
            "INTERVAL_SEC",
            "SCHED_INTERVAL_SEC",
        ),
        description="Интервал будильника (сек)",
    )

    TASK_TIMEOUT_SEC: int = Field(
        default=300,
        ge=1,
        le=86400,
        validation_alias=AliasChoices(
            "TASK_TIMEOUT_SEC",
            "SCHED_TASK_TIMEOUT_SEC",
        ),
        description="Таймаут одной задачи (сек)",
    )

    BACKOFF_START_SEC: int = Field(
        default=5,
        ge=1,
        le=3600,
        validation_alias=AliasChoices(
            "BACKOFF_START_SEC",
            "SCHED_BACKOFF_START_SEC",
        ),
    )

    BACKOFF_MAX_SEC: int = Field(
        default=300,
        ge=1,
        le=86400,
        validation_alias=AliasChoices(
            "BACKOFF_MAX_SEC",
            "SCHED_BACKOFF_MAX_SEC",
        ),
    )

    MAX_PARALLEL_TASKS: int = Field(
        default=3,
        ge=1,
        le=64,
        validation_alias=AliasChoices(
            "MAX_PARALLEL_TASKS",
            "SCHED_MAX_PARALLEL_TASKS",
        ),
    )

    JITTER_SEC: int = Field(
        default=7,
        ge=0,
        le=3600,
        validation_alias=AliasChoices(
            "JITTER_SEC",
            "SCHED_JITTER_SEC",
        ),
    )

    HEALTH_FILE: str = Field(
        default="/app/runtime/scheduler_health.json",
        validation_alias=AliasChoices(
            "HEALTH_FILE",
            "SCHEDULER_HEALTH_FILE",
            "SCHED_HEALTH_FILE",
        ),
    )

    HEALTH_MAX_AGE_SEC: int = Field(
        default=900,
        ge=1,
        le=86400,
        validation_alias=AliasChoices(
            "HEALTH_MAX_AGE_SEC",
            "SCHEDULER_HEALTH_MAX_AGE_SEC",
            "SCHED_HEALTH_MAX_AGE_SEC",
        ),
    )

    # Канонический «единый тик» = 10 минут. Можно менять через env.
    model_config = SettingsConfigDict(extra="ignore")

    @model_validator(mode="after")
    def _validate_backoff_order(self) -> SchedulerSettings:
        """Максимальный backoff не может быть меньше начального."""
        if self.BACKOFF_MAX_SEC < self.BACKOFF_START_SEC:
            raise ValueError(
                "BACKOFF_MAX_SEC должен быть >= BACKOFF_START_SEC"
            )
        return self


def tasks_lock_retention_days() -> int:
    (
        'Read the existing task-lock retention setting at each '
        'maintenance pass.'
    )
    return int(os.getenv("TASKS_LOCK_RETENTION_DAYS", "45"))


def daily_delivery_enabled() -> bool:
    (
        'Separate explicit rollout gate; default user preferences '
        'remain ON.'
    )
    return (
        os.getenv("EFHC_DAILY_REPORT_DELIVERY_ENABLED", "")
        .strip()
        .lower()
        == "true"
    )


def test_daily_delivery_start_period() -> datetime | None:
    (
        'Explicit Genesis TEST fan-out authorization, never '
        'retroactive.'
    )
    if (
        not daily_delivery_enabled()
        or os.getenv("ENV", "").strip().lower() != "local"
        or os.getenv("EFHC_DEMO_ENABLED", "").strip().lower()
        not in {"1", "true", "yes", "on"}
        or os.getenv("DEMO_DATASET", "").strip().lower() != "genesis"
        or os.getenv("ALLOW_REAL_FUNDS", "").strip().lower()
        not in {"0", "false"}
    ):
        return None
    raw = os.getenv(
        "EFHC_DAILY_REPORT_TEST_START_PERIOD_END", ""
    ).strip()
    try:
        start = datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=UTC
        )
    except ValueError:
        return None
    if start.strftime("%Y-%m-%dT%H:%M:%SZ") != raw or (
        start.hour,
        start.minute,
        start.second,
    ) != (13, 0, 0):
        return None
    return start


def daily_delivery_allowed_for_period(period_end: datetime) -> bool:
    (
        'Preserve production gate; fail closed in TEST before the '
        'authorized boundary.'
    )
    if not daily_delivery_enabled() or period_end.utcoffset() is None:
        return False
    if os.getenv("EFHC_DEMO_ENABLED", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        start = test_daily_delivery_start_period()
        return start is not None and start <= period_end.astimezone(
            UTC
        ) <= datetime.now(UTC)
    return True


def personal_test_owner_for_period(period_end: datetime) -> int | None:
    (
        'One nominated native owner in one completed isolated Genesis '
        'TEST period.\n\n    The TEST adapter pins the database and '
        'overwrites the Admin allowlist\n    from its private '
        'repository. Never infer an owner from a Telegram ID or\n    '
        'the number of eligible preferences. The global delivery gate '
        'stays OFF.\n    '
    )
    if (
        daily_delivery_enabled()
        or os.getenv("ENV", "").strip().lower() != "local"
        or os.getenv("EFHC_DEMO_ENABLED", "").strip().lower()
        not in {
            "1",
            "true",
            "yes",
            "on",
        }
        or os.getenv("DEMO_DATASET", "").strip().lower() != "genesis"
        or os.getenv("ALLOW_REAL_FUNDS", "").strip().lower()
        not in {"0", "false"}
    ):
        return None
    raw = os.getenv(
        "EFHC_DAILY_REPORT_TEST_OWNER_GLOBAL_ID", ""
    ).strip()
    allowlist = {
        value.strip()
        for value in os.getenv("EFHC_TEST_ADMIN_GLOBAL_IDS", "").split(
            ","
        )
    }
    # The canonical TEST whitelist permits reserved synthetic guest
    # slots;
    # a personal Telegram report must target a post-Genesis native
    # account.
    if (
        len(raw) != 10
        or not raw.isascii()
        or not raw.isdecimal()
        or not 16_000 < int(raw) <= 9_999_999_999
        or int(raw) == 1_313_131_313
        or raw not in allowlist
        or period_end.utcoffset() is None
    ):
        return None
    period = os.getenv("EFHC_DAILY_REPORT_TEST_PERIOD_END", "").strip()
    if period != period_end.astimezone(UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    ):
        return None
    return int(raw)


def configured_test_preview_request() -> tuple[int, str] | None:
    (
        'One explicit, expiring external OWNER request for an '
        'interactive TEST preview.'
    )
    if (
        os.getenv("ENV", "").strip().lower() != "local"
        or os.getenv("EFHC_DEMO_ENABLED", "").strip().lower()
        not in {"1", "true", "yes", "on"}
        or os.getenv("DEMO_DATASET", "").strip().lower() != "genesis"
        or os.getenv("ALLOW_REAL_FUNDS", "").strip().lower()
        not in {"0", "false"}
    ):
        return None
    raw = os.getenv(
        "EFHC_DAILY_REPORT_TEST_OWNER_GLOBAL_ID", ""
    ).strip()
    allowlist = {
        value.strip()
        for value in os.getenv("EFHC_TEST_ADMIN_GLOBAL_IDS", "").split(
            ","
        )
    }
    nonce = os.getenv("EFHC_DAILY_REPORT_TEST_PREVIEW_ID", "").strip()
    if (
        len(raw) != 10
        or not raw.isascii()
        or not raw.isdecimal()
        or not 16_000 < int(raw) <= 9_999_999_999
        or int(raw) == 1_313_131_313
        or raw not in allowlist
        or re.fullmatch(r"[A-Za-z0-9_-]{16,96}", nonce) is None
    ):
        return None
    expiry = os.getenv(
        "EFHC_DAILY_REPORT_TEST_PREVIEW_EXPIRES_AT", ""
    ).strip()
    try:
        until = datetime.strptime(expiry, "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=UTC
        )
    except ValueError:
        return None
    now = datetime.now(UTC)
    if not 0 < (until - now).total_seconds() <= 7200:
        return None
    return int(raw), nonce


__all__ = [
    "SchedulerSettings",
    "tasks_lock_retention_days",
    "daily_delivery_enabled",
    "personal_test_owner_for_period",
    "test_daily_delivery_start_period",
    "daily_delivery_allowed_for_period",
    "configured_test_preview_request",
]
