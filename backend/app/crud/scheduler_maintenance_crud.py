from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.models.ads_models import (
    AdEvent,
    AdProviderDailyMetric,
    AdSession,
)
from app.models.transactions_models import WithdrawalRequest
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def clear_ads_daily_metrics(db: AsyncSession, day: date):
    return await db.execute(
        delete(AdProviderDailyMetric).where(
            AdProviderDailyMetric.metric_date == day
        )
    )


async def read_ads_daily_events(
    db: AsyncSession, start: datetime, end: datetime
):
    return await db.execute(
        select(
            AdEvent.provider.label("provider"),
            AdSession.country_code.label("country_code"),
            AdSession.app_language.label("app_language"),
            AdEvent.task_code.label("task_code"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "ad_requested")
            .label("requests"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "provider_selected")
            .label("fills"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "impression")
            .label("impressions"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "completed")
            .label("completed_views"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "valued")
            .label("valued_events"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "click")
            .label("clicks"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "fallback_in")
            .label("fallbacks_in"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "fallback_out")
            .label("fallbacks_out"),
            func.count(AdEvent.id)
            .filter(
                AdEvent.event_type.in_(
                    (
                        "provider_error",
                        "timeout",
                        "preload_failed",
                        "fraud_rejected",
                    )
                )
            )
            .label("errors"),
            func.count(AdEvent.id)
            .filter(AdEvent.event_type == "no_fill")
            .label("no_fill"),
        )
        .join(AdSession, AdSession.session_id == AdEvent.session_id)
        .where(
            AdEvent.ts >= start,
            AdEvent.ts < end,
            AdEvent.provider.is_not(None),
            AdSession.test_mode.is_(False),
        )
        .group_by(
            AdEvent.provider,
            AdSession.country_code,
            AdSession.app_language,
            AdEvent.task_code,
        )
    )


async def read_ads_daily_revenue(
    db: AsyncSession, start: datetime, end: datetime
):
    return await db.execute(
        select(
            AdSession.actual_provider.label("provider"),
            AdSession.country_code.label("country_code"),
            AdSession.app_language.label("app_language"),
            AdSession.task_code.label("task_code"),
            func.coalesce(
                func.sum(AdSession.estimated_revenue_usd), 0
            ).label("estimated"),
            func.coalesce(
                func.sum(AdSession.actual_revenue_usd), 0
            ).label("confirmed"),
        )
        .where(
            AdSession.started_at >= start,
            AdSession.started_at < end,
            AdSession.test_mode.is_(False),
            AdSession.actual_provider.is_not(None),
        )
        .group_by(
            AdSession.actual_provider,
            AdSession.country_code,
            AdSession.app_language,
            AdSession.task_code,
        )
    )


def stage_ads_daily_metric(
    db: AsyncSession, row: AdProviderDailyMetric
) -> None:
    db.add(row)


async def expire_ads(db: AsyncSession):
    return await db.execute(
        text(
            "UPDATE efhc_core.ads\n"
            "SET status = 'inactive'\n"
            "WHERE status = 'active'\n"
            "AND ends_at IS NOT NULL\n"
            "AND ends_at < NOW()"
        )
    )


async def activate_ads(db: AsyncSession):
    return await db.execute(
        text(
            "UPDATE efhc_core.ads\n"
            "SET status = 'active'\n"
            "WHERE status IN ('draft', 'inactive')\n"
            "AND (starts_at IS NULL OR starts_at <= NOW())\n"
            "AND (ends_at IS NULL OR ends_at >= NOW())"
        )
    )


async def delete_credited_task_locks(
    db: AsyncSession, cutoff: datetime
):
    return await db.execute(
        text(
            "DELETE FROM efhc_core.task_complete_lock\n"
            "WHERE credited = TRUE\n"
            "AND created_at < :cutoff"
        ),
        {"cutoff": cutoff},
    )


async def insert_daily_report_log(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "INSERT INTO efhc_core.admin_events "
            "(event_type, title, payload, created_at) "
            "VALUES (:t, :title, :payload, NOW())"
        ),
        params,
    )


async def read_pending_withdrawals(db: AsyncSession):
    return await db.execute(
        select(WithdrawalRequest).where(
            WithdrawalRequest.status == "PENDING"
        )
    )


async def try_ton_advisory_lock(db: AsyncSession, k1: int, k2: int):
    return await db.execute(
        text("SELECT pg_try_advisory_xact_lock(:k1, :k2)"),
        {"k1": k1, "k2": k2},
    )


async def increment_reconcile_counter(db: AsyncSession, key: str):
    return await db.execute(
        text(
            "INSERT INTO efhc_core.app_settings (key, value) "
            "VALUES (:key, '1') "
            "ON CONFLICT (key) DO UPDATE SET "
            "value = (CASE WHEN app_settings.value ~ '^[0-9]+$' "
            "THEN app_settings.value::bigint ELSE 0 END + 1)::text, "
            "updated_at = now() RETURNING value"
        ),
        {"key": key},
    )


async def record_reconcile_success(db: AsyncSession):
    return await db.execute(
        text(
            "INSERT INTO efhc_core.app_settings (key, value) "
            "VALUES ('scheduler.ton_reconcile_last_success_at', "
            "now()::text) ON CONFLICT (key) DO UPDATE SET "
            "value = EXCLUDED.value, updated_at = now()"
        )
    )


async def insert_ton_scheduler_log(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                'INSERT INTO efhc_core.scheduler_task_log (task_name, '
                'status, error_text, executed_at, duration_sec, '
                'payload, created_at, updated_at) VALUES '
                "('check_ton_inbox', :status, :error_text, NOW(), "
                ':dur, CAST(:payload AS json), NOW(), NOW())'
            
        ),
        params,
    )


async def read_ton_activity_last_success(db: AsyncSession):
    return await db.execute(
        text(
            
                'SELECT value FROM efhc_core.app_settings WHERE key = '
                "'scheduler.ton_activity_last_success_at' LIMIT 1"
            
        )
    )


async def record_ton_activity_success(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "INSERT INTO efhc_core.app_settings (key, value) "
            "VALUES ('scheduler.ton_activity_last_success_at', :value) "
            "ON CONFLICT (key) DO UPDATE SET "
            "value = EXCLUDED.value, updated_at = now()"
        ),
        params,
    )


async def read_ton_provider_progress(db: AsyncSession, key: str):
    return await db.execute(
        text(
            "SELECT value FROM efhc_core.app_settings WHERE key = :key"
        ),
        {"key": key},
    )


async def compare_set_ton_provider_progress(
    db: AsyncSession,
    key: str,
    expected: str | None,
    value: str,
) -> bool:
    """Atomic insert/CAS; caller owns commit or rollback."""
    if expected is None:
        statement = text(
            
                'INSERT INTO efhc_core.app_settings (key, value) '
                'VALUES (:key, :value) ON CONFLICT (key) DO NOTHING '
                'RETURNING key'
            
        )
        params = {"key": key, "value": value}
    else:
        statement = text(
            
                'UPDATE efhc_core.app_settings SET value = :value, '
                'updated_at = now() WHERE key = :key AND value = '
                ':expected RETURNING key'
            
        )
        params = {"key": key, "value": value, "expected": expected}
    result = await db.execute(statement, params)
    return result.scalar_one_or_none() is not None


async def insert_ton_candidate_diagnostic(
    db: AsyncSession, params: dict[str, Any]
):
    (
        'Existing scheduler log, not a financial inbox/claim or retry '
        'source.'
    )
    return await db.execute(
        text(
            
                'INSERT INTO efhc_core.scheduler_task_log (task_name, '
                'status, error_text, executed_at, duration_sec, '
                'payload, created_at, updated_at) VALUES (:task_name, '
                ':status, :error_text, NOW(), :duration, CAST(:payload '
                'AS json), NOW(), NOW())'
            
        ),
        params,
    )

async def mark_shop_submission(
    db: AsyncSession, params: dict[str, Any]
):
    """A durable wallet-submission hint, not chain proof."""
    return await db.execute(
        text(
            """
            INSERT INTO efhc_core.scheduler_task_log
               (global_id, task_name, status, payload)
            SELECT :owner, 'shop_payment_submitted', 'submitted',
                   json_build_object('intent_id',
                                     CAST(:iid AS text))
             WHERE NOT EXISTS (
                SELECT 1 FROM efhc_core.scheduler_task_log
                 WHERE global_id = :owner
                   AND task_name = 'shop_payment_submitted'
                   AND payload->>'intent_id' = CAST(:iid AS text)
             )
            """
        ),
        params,
    )


async def admit_shop_submission_check(
    db: AsyncSession, params: dict[str, Any]
):
    """Under the existing provider guard: hard per-intent quota."""
    return await db.execute(
        text(
            """
            INSERT INTO efhc_core.scheduler_task_log
                (global_id, task_name, status, payload, executed_at)
            SELECT :owner, 'shop_payment_check', 'running',
                   json_build_object('intent_id',
                                     CAST(:iid AS text)), NOW()
              FROM (
                 SELECT COUNT(*) AS attempts,
                        MAX(created_at) AS recent
                   FROM efhc_core.scheduler_task_log
                  WHERE global_id = :owner
                    AND task_name = 'shop_payment_check'
                    AND payload->>'intent_id' = CAST(:iid AS text)
              ) prior
             WHERE attempts < 4
               AND (recent IS NULL OR
                    recent <= NOW() - INTERVAL '5 seconds')
             RETURNING id
            """
        ),
        params,
    )


async def finish_shop_submission_check(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.scheduler_task_log
               SET status = :status, error_text = :error_text,
                   updated_at = NOW(),
                   duration_sec = :duration
             WHERE id = :id AND task_name = 'shop_payment_check'
            """
        ),
        params,
    )
