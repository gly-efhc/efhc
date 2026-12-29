from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def write_delivery_status(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.withdraw_outcome_events
            SET source_snapshot = jsonb_set(
                    COALESCE(source_snapshot, '{}'::jsonb),
                    CAST(:path AS text[]),
                    to_jsonb(CAST(:status AS text)),
                    true
                ),
                updated_at = timezone('utc', now())
            WHERE withdraw_request_id = :request_id
            """
        ),
        params,
    )


async def read_user_language_meta(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT u.meta, p.language FROM efhc_core.users u "
            "LEFT JOIN efhc_core.user_notification_preferences p "
            "ON p.global_id = u.global_id "
            "WHERE u.global_id = :global_id LIMIT 1"
        ),
        params,
    )


async def read_outcome_template(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT content FROM efhc_core.system_templates "
            "WHERE key = :key LIMIT 1"
        ),
        params,
    )


async def read_withdraw_fallback_promo(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            "SELECT id, title, body, cta_label, cta_url "
            "FROM efhc_core.outcome_fallback_promos "
            "WHERE domain = 'withdraw_success' "
            "AND locale IN (:locale, 'ru') "
            "AND (context = :context OR context IS NULL) "
            "AND is_active = TRUE "
            "ORDER BY CASE WHEN locale = :locale "
            "THEN 0 ELSE 1 END, "
            "CASE WHEN context = :context "
            "THEN 0 ELSE 1 END, id ASC "
            "LIMIT 1"
        ),
        params,
    )


async def upsert_withdraw_outcome(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            INSERT INTO efhc_core.withdraw_outcome_events (
                withdraw_request_id,
                global_id,
                tg_id,
                outcome_kind,
                locale,
                comment_template_key,
                comment_text,
                comment_source,
                manual_override_used,
                auto_translated,
                promo_enabled,
                promo_key,
                promo_title,
                promo_body,
                promo_cta_label,
                promo_cta_url,
                promo_source,
                source_snapshot
            ) VALUES (
                :withdraw_request_id,
                :global_id,
                :tg_id,
                :outcome_kind,
                :locale,
                :comment_template_key,
                :comment_text,
                :comment_source,
                :manual_override_used,
                :auto_translated,
                :promo_enabled,
                :promo_key,
                :promo_title,
                :promo_body,
                :promo_cta_label,
                :promo_cta_url,
                :promo_source,
                CAST(:source_snapshot AS jsonb)
            )
            ON CONFLICT (withdraw_request_id) DO UPDATE SET
                global_id = EXCLUDED.global_id,
                tg_id = EXCLUDED.tg_id,
                outcome_kind = EXCLUDED.outcome_kind,
                locale = EXCLUDED.locale,
                comment_template_key = EXCLUDED.comment_template_key,
                comment_text = EXCLUDED.comment_text,
                comment_source = EXCLUDED.comment_source,
                manual_override_used = EXCLUDED.manual_override_used,
                auto_translated = EXCLUDED.auto_translated,
                promo_enabled = EXCLUDED.promo_enabled,
                promo_key = EXCLUDED.promo_key,
                promo_title = EXCLUDED.promo_title,
                promo_body = EXCLUDED.promo_body,
                promo_cta_label = EXCLUDED.promo_cta_label,
                promo_cta_url = EXCLUDED.promo_cta_url,
                promo_source = EXCLUDED.promo_source,
                source_snapshot = EXCLUDED.source_snapshot,
                updated_at = timezone('utc', now())
            """
        ),
        params,
    )


async def read_admin_withdraw_preview(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT id, tg_id, status, global_id
                FROM efhc_core.withdraw_requests
                WHERE id = :request_id
                LIMIT 1
                """
        ),
        params,
    )


async def read_owner_withdraw_outcome(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
        SELECT
            wr.id,
            wr.tg_id,
            woe.outcome_kind,
            woe.locale,
            woe.comment_template_key,
            woe.comment_text,
            woe.comment_source,
            woe.manual_override_used,
            woe.auto_translated,
            woe.promo_enabled,
            woe.promo_key,
            woe.promo_title,
            woe.promo_body,
            woe.promo_cta_label,
            woe.promo_cta_url,
            woe.promo_source,
            woe.source_snapshot,
            wr.status,
            wr.global_id
        FROM efhc_core.withdraw_requests wr
        LEFT JOIN efhc_core.withdraw_outcome_events woe
          ON woe.withdraw_request_id = wr.id
        WHERE wr.id = :request_id
          AND wr.global_id = :global_id
        LIMIT 1
        """
        ),
        params,
    )
