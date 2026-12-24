"""Canonical scheduler runtime configuration, independent of the worker service."""

from __future__ import annotations

import os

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
    """Read the existing task-lock retention setting at each maintenance pass."""
    return int(os.getenv("TASKS_LOCK_RETENTION_DAYS", "45"))


def daily_delivery_enabled() -> bool:
    """Separate explicit rollout gate; default user preferences remain ON."""
    return os.getenv("EFHC_DAILY_REPORT_DELIVERY_ENABLED", "").strip().lower() == "true"


__all__ = ["SchedulerSettings", "tasks_lock_retention_days", "daily_delivery_enabled"]
