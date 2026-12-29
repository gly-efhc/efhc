from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def lock_payout_hash(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:tx_hash))"), params
    )


async def read_conflicting_payout(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT id
                  FROM efhc_core.withdraw_requests
                 WHERE tx_hash = ANY(CAST(:aliases AS text[]))
                   AND id <> :wid
                 LIMIT 1
                """
        ),
        params,
    )


async def probe_legacy_bonus_table(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = :schema
          AND table_name = 'bonus_awards'
        LIMIT 1
        """
        ),
        params,
    )


async def read_admin_wallet_binding(
    db: AsyncSession,
    params: dict[str, Any],
    *,
    SCHEMA_CORE: str,
    conditions: list[str],
):
    return await db.execute(
        text(
            "SELECT id, wallet_address, wallet_app, is_primary, "
            "is_active, proof_verified "
            f"FROM {SCHEMA_CORE}.wallet_bindings "
            f"WHERE {' AND '.join(conditions)} "
            "ORDER BY id ASC LIMIT 2"
        ),
        params,
    )


async def lock_payout_reservation(
    db: AsyncSession, params: dict[str, Any], *, SCHEMA_CORE: str
):
    return await db.execute(
        text(
            f"""
                    SELECT id, global_id, amount, status, external_address,
                           processing_idempotency_key, payout_ref, tx_hash, hold_done, refund_done, cancel_requested_at
                      FROM {SCHEMA_CORE}.withdraw_requests
                     WHERE id = :wid
                     FOR UPDATE
                    """
        ),
        params,
    )


async def write_payout_reservation(
    db: AsyncSession, params: dict[str, Any], *, SCHEMA_CORE: str
):
    return await db.execute(
        text(
            f"""
                UPDATE {SCHEMA_CORE}.withdraw_requests
                   SET processing_idempotency_key = :ik,
                       payout_ref = :payout_ref,
                       error_message = NULL,
                       updated_at = NOW() AT TIME ZONE 'UTC'
                 WHERE id = :wid
                   AND status = 'PENDING'
                   AND cancel_requested_at IS NULL
                   AND processing_idempotency_key IS NULL
                   AND payout_ref IS NULL
                   AND tx_hash IS NULL
                """
        ),
        params,
    )


async def release_rejected_payout_attempt(
    db: AsyncSession, params: dict[str, Any], *, SCHEMA_CORE: str
):
    (
        'Compare-and-set the exact still-held, unsigned reservation '
        'only.'
    )
    return await db.execute(
        text(f"""
            UPDATE {SCHEMA_CORE}.withdraw_requests
               SET processing_idempotency_key = NULL, payout_ref = NULL,
                   updated_at = NOW() AT TIME ZONE 'UTC'
             WHERE id = :wid AND status = 'PENDING'
               AND processing_idempotency_key = :ik AND payout_ref = :ref
               AND tx_hash IS NULL AND hold_done IS TRUE AND refund_done IS FALSE
        """),
        params,
    )


async def read_payout_reservation(
    db: AsyncSession, params: dict[str, Any], *, SCHEMA_CORE: str
):
    return await db.execute(
        text(
            f"""
                    SELECT id, amount, status, external_address,
                           processing_idempotency_key, payout_ref, tx_hash, cancel_requested_at
                      FROM {SCHEMA_CORE}.withdraw_requests
                     WHERE id = :wid
                    """
        ),
        params,
    )


async def lock_withdrawal_for_payment(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT
                    id,
                    tg_id,
                    global_id,
                    amount,
                    status,
                    idempotency_key,
                    hold_done,
                    refund_done,
                    external_address,
                    tx_hash,
                    payout_ref,
                    processing_idempotency_key,
                    error_message
                FROM efhc_core.withdraw_requests
                WHERE id = :wid
                FOR UPDATE"""
        ),
        params,
    )


async def mark_hold_done(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.withdraw_requests
                        SET hold_done = TRUE,
                            updated_at = NOW() AT TIME ZONE 'UTC'
                        WHERE id = :wid
                          AND status = 'PENDING'"""
        ),
        params,
    )


async def write_payout_error(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.withdraw_requests
                        SET processing_idempotency_key = :ik,
                            error_message = :err,
                            updated_at = NOW() AT TIME ZONE 'UTC'
                        WHERE id = :wid
                          AND status = 'PENDING'"""
        ),
        params,
    )


async def mark_paid(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text("""
                UPDATE efhc_core.withdraw_requests 
                   SET status = 'PAID',
                       processing_idempotency_key = :ik,
                       tx_hash = COALESCE(:txh, tx_hash),
                       payout_ref = COALESCE(:pref, payout_ref),
                       error_message = NULL,
                       processed_at = NOW() AT TIME ZONE 'UTC'
                 WHERE id = :wid
                   AND status = 'PENDING'
                """),
        params,
    )


async def lock_payout_evidence(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n                    SELECT id, global_id, amount, '
                'status, external_address,\n                           '
                'payout_ref, tx_hash, processing_idempotency_key, '
                'hold_done, refund_done, cancel_requested_at\n         '
                '             FROM efhc_core.withdraw_requests\n       '
                '              WHERE id = :wid\n                     '
                'FOR UPDATE\n                    '
            
        ),
        params,
    )


async def read_conflicting_payout_external_message(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
        SELECT id FROM efhc_core.withdraw_requests
         WHERE id <> :wid AND payout_ref LIKE 'wpr3:%'
           AND RIGHT(payout_ref, 44) = :suffix
         LIMIT 1
        """
        ),
        params,
    )


async def bind_payout_external_message(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n        UPDATE efhc_core.withdraw_requests\n        '
                '   SET payout_ref = :updated_ref, updated_at = NOW() '
                "AT TIME ZONE 'UTC'\n         WHERE id = :wid AND "
                "status = 'PENDING' AND tx_hash IS NULL\n           "
                'AND payout_ref = :previous_ref AND '
                'processing_idempotency_key = :ik\n        '
            
        ),
        params,
    )


async def write_payout_evidence(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                UPDATE efhc_core.withdraw_requests
                   SET payout_ref = COALESCE(payout_ref, :payout_ref),
                       tx_hash = COALESCE(tx_hash, :tx_hash),
                       updated_at = NOW() AT TIME ZONE 'UTC'
                 WHERE id = :wid AND status = 'PENDING'
                """
        ),
        params,
    )


async def lock_rejected_withdrawal(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT
                    id,
                    tg_id,
                    global_id,
                    amount,
                    status,
                    idempotency_key,
                    hold_done,
                    refund_done,
                    processing_idempotency_key
                FROM efhc_core.withdraw_requests
                WHERE id = :wid
                FOR UPDATE
                """
        ),
        params,
    )


async def read_payout_ref(
    db: AsyncSession, params: dict[str, Any], *, SCHEMA_CORE: str
):
    return await db.execute(
        text(
            f"SELECT payout_ref FROM {SCHEMA_CORE}.withdraw_requests "
            "WHERE id = :wid"
        ),
        params,
    )


async def mark_rejected(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                UPDATE efhc_core.withdraw_requests
                   SET status = 'REJECTED',
                       processing_idempotency_key = :ik,
                       error_message = :reason,
                       processed_at = NOW() AT TIME ZONE 'UTC'
                 WHERE id = :wid
                   AND status = 'PENDING'
                RETURNING
                   tg_id,
                   global_id,
                   amount,
                   idempotency_key,
                   hold_done,
                   refund_done
                """
        ),
        params,
    )


async def mark_refunded(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                    UPDATE efhc_core.withdraw_requests
                       SET refund_done = TRUE,
                           updated_at = NOW() AT TIME ZONE 'UTC'
                     WHERE id = :wid
                       AND status = 'REJECTED'
                       AND hold_done = TRUE
                       AND refund_done = FALSE
                    """
        ),
        params,
    )


async def read_legacy_bonus_awards(
    db: AsyncSession,
    params: dict[str, Any],
    *,
    SCHEMA_ADMIN: str,
    SCHEMA_CORE: str,
    where_clause: str,
    order: str,
):
    return await db.execute(
        text(
            """
            SELECT
                b.id,
                u.global_id,
                b.amount,
                b.status,
                b.source,
                b.created_at,
                b.processed_at,
                b.meta_json,
                COALESCE(u.is_vip, FALSE) AS is_vip
            FROM efhc_admin.bonus_awards b
            JOIN efhc_core.user_identities ui
              ON ui.provider = 'telegram'
             AND ui.provider_tenant = 'default'
             AND ui.provider_subject = CAST(b.tg_id AS TEXT)
             AND ui.status = 'active'
             AND ui.is_verified = TRUE
            JOIN efhc_core.users u ON u.global_id = ui.global_id
            WHERE {where_clause}
            ORDER BY b.id {order}
            LIMIT :limit OFFSET :offset
            """.replace("efhc_admin", SCHEMA_ADMIN)
            .replace("efhc_core", SCHEMA_CORE)
            .replace("{where_clause}", where_clause)
            .replace("{order}", order)
        ),
        params,
    )


async def lock_legacy_bonus_award(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT
                    id,
                    ba.tg_id,
                    u.global_id,
                    ba.amount,
                    ba.status,
                    ba.processing_idempotency_key,
                    ba.source
                FROM efhc_admin.bonus_awards ba
                JOIN efhc_core.user_identities ui
                  ON ui.provider = 'telegram'
                 AND ui.provider_tenant = 'default'
                 AND ui.provider_subject = CAST(ba.tg_id AS TEXT)
                 AND ui.status = 'active'
                 AND ui.is_verified = TRUE
                JOIN efhc_core.users u ON u.global_id = ui.global_id
                WHERE ba.id = :aid
                FOR UPDATE"""
        ),
        params,
    )


async def write_legacy_bonus_error(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            UPDATE efhc_admin.bonus_awards
                    SET status = 'ERROR',
                        processing_idempotency_key=:ik,
                        processed_at = NOW() AT TIME ZONE 'UTC'
                    WHERE id = :aid
                      AND status = 'PENDING'"""
        ),
        params,
    )


async def mark_legacy_bonus_paid(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            UPDATE efhc_admin.bonus_awards
                SET status = 'PAID',
                    processing_idempotency_key=:ik,
                    processed_at = NOW() AT TIME ZONE 'UTC'
                WHERE id = :aid
                  AND status = 'PENDING'"""
        ),
        params,
    )


async def lock_legacy_bonus_rejection(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT id, status
                FROM efhc_admin.bonus_awards
                WHERE id = :aid
                LIMIT 1"""
        ),
        params,
    )


async def mark_legacy_bonus_rejected(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            UPDATE efhc_admin.bonus_awards
                SET status = 'REJECTED',
                    processed_at = NOW() AT TIME ZONE 'UTC'
                WHERE id = :aid
                  AND status = 'PENDING'"""
        ),
        params,
    )


async def read_payout_intent(
    db: AsyncSession, params: dict[str, Any], *, SCHEMA_ADMIN: str
):
    return await db.execute(
        text(f"""
        SELECT details_json->'meta' AS intent, admin_id, actor_global_id, details_json
          FROM {SCHEMA_ADMIN}.admin_action_log
         WHERE action = 'WITHDRAWAL_PAYOUT_ATTEMPT_RESERVED'
           AND target_type = 'withdrawal' AND target_id = :target_id
           AND details_json->'meta'->>'idempotency_key' = :ik
         ORDER BY id DESC LIMIT 2
    """),
        params,
    )


async def read_payout_nonce(
    db: AsyncSession, params: dict[str, Any], *, SCHEMA_ADMIN: str
):
    return await db.execute(
        text(f"""
        SELECT 1 FROM {SCHEMA_ADMIN}.admin_action_log
         WHERE action = 'WITHDRAWAL_PAYOUT_ATTEMPT_RESERVED'
           AND details_json->'meta'->>'query_id' = :query_id
         LIMIT 1
    """),
        params,
    )


async def delete_payout_progress(db: AsyncSession, key: str):
    return await db.execute(
        text("DELETE FROM efhc_core.app_settings WHERE key = :key"),
        {"key": key},
    )


async def list_pending_payout_claims(
    db: AsyncSession,
    params: dict[str, Any],
    *,
    SCHEMA_CORE: str,
    SCHEMA_ADMIN: str,
):
    return await db.execute(
        text(f"""
        SELECT w.id, w.payout_ref FROM {SCHEMA_CORE}.withdraw_requests w
         WHERE w.status = 'PENDING' AND w.payout_ref IS NOT NULL
           AND w.processing_idempotency_key IS NOT NULL
           AND w.refund_done IS FALSE
           AND w.id > :after_id
           AND NOT EXISTS (
                SELECT 1 FROM {SCHEMA_ADMIN}.admin_action_log finished
                 WHERE finished.action = 'WITHDRAWAL_PAYOUT_RECONCILIATION_EXPIRED'
                   AND finished.target_type = 'withdrawal' AND finished.target_id = CAST(w.id AS text)
                   AND finished.details_json->'meta'->>'idempotency_key' = w.processing_idempotency_key
                   AND (w.cancel_requested_at IS NULL OR finished.created_at >= w.cancel_requested_at))
           AND (w.tx_hash IS NOT NULL OR w.payout_ref LIKE 'wpr3:%'
                OR (w.cancel_requested_at IS NOT NULL
                    AND (w.payout_ref LIKE 'wpr1:%' OR w.payout_ref LIKE 'wpr2:%')
                    AND ((w.cancel_requested_at >= now() - interval '45 minutes'
                        AND NOT EXISTS (SELECT 1 FROM efhc_core.app_settings s
                            WHERE s.key = 'payout.legacy.review.' || w.id::text))
                        OR EXISTS (SELECT 1 FROM efhc_core.app_settings s
                            WHERE s.key = 'payout.legacy.review.' || w.id::text
                              AND CASE WHEN pg_input_is_valid(s.value, 'jsonb')
                                THEN s.value::jsonb ELSE jsonb_build_object() END
                                  @> jsonb_build_object('self_payout', true, 'candidate_count', 0,
                                      'indexed_window_complete', true, 'absence_proven', false))))
                OR EXISTS (
                SELECT 1 FROM {SCHEMA_ADMIN}.admin_action_log a
                 WHERE a.action = 'WITHDRAWAL_PAYOUT_ATTEMPT_RESERVED'
                   AND a.target_type = 'withdrawal' AND a.target_id = CAST(w.id AS text)
                   AND a.details_json->'meta'->>'idempotency_key' = w.processing_idempotency_key
                   AND a.details_json->'meta'->>'query_id' IS NOT NULL))
         ORDER BY w.id ASC LIMIT :limit
    """),
        params,
    )


async def read_legacy_payout_authority(
    db: AsyncSession, params: dict[str, Any], *, SCHEMA_ADMIN: str
):
    return await db.execute(
        text(f"""
        SELECT details_json, admin_id, actor_global_id, created_at
          FROM {SCHEMA_ADMIN}.admin_action_log
         WHERE action = 'WITHDRAWAL_PAYOUT_ATTEMPT_RESERVED'
           AND target_type = 'withdrawal' AND target_id = :target_id
         ORDER BY id DESC LIMIT 2
    """),
        params,
    )


async def read_legacy_payout_receipt_audit(
    db: AsyncSession, params: dict[str, Any], *, SCHEMA_ADMIN: str
):
    return await db.execute(
        text(f"""
        SELECT details_json, actor_global_id
          FROM {SCHEMA_ADMIN}.admin_action_log
         WHERE action = 'WITHDRAWAL_PAYOUT_EVIDENCE'
           AND target_type = 'withdrawal' AND target_id = :target_id
         ORDER BY id DESC LIMIT 2
    """),
        params,
    )
