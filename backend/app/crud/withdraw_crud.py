from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.models.admin_models import AdminWhitelist, IdempotencyKey
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_request_by_idempotency(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                        SELECT id, tg_id, amount, status,
                               idempotency_key, hold_done,
                               refund_done, payout_ref,
                               created_at, updated_at, global_id,
                               external_address, cancel_requested_at
                          FROM efhc_core.withdraw_requests
                         WHERE idempotency_key = :idempotency_key
                         FOR UPDATE
                        """
        ),
        params,
    )


async def check_owner_identity(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                        SELECT EXISTS(
                          SELECT 1 FROM efhc_core.withdraw_requests
                           WHERE global_id = :global_id
                             AND status = :status
                        )
                        """
        ),
        params,
    )


async def insert_request(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                            INSERT INTO efhc_core.withdraw_requests
                              (tg_id, global_id, amount, status,
                               idempotency_key, external_address)
                            VALUES
                              (:tg_id, :global_id, :amount, :status,
                               :idempotency_key, :external_address)
                            RETURNING
                              id, tg_id, amount, status,
                              idempotency_key, hold_done,
                              refund_done, payout_ref,
                              created_at, updated_at, global_id
                            """
        ),
        params,
    )


async def read_main_balance(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                            SELECT COALESCE(main_balance, 0)
                              FROM efhc_core.users
                             WHERE global_id = :global_id
                             FOR UPDATE
                            """
        ),
        params,
    )


async def mark_hold_done(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                        UPDATE efhc_core.withdraw_requests
                           SET hold_done = TRUE, updated_at = now()
                         WHERE id = :request_id
                           AND global_id = :global_id
                           AND status = :status
                        RETURNING
                          id, tg_id, amount, status, idempotency_key,
                          hold_done, refund_done, payout_ref,
                          created_at, updated_at, global_id
                        """
        ),
        params,
    )


async def lock_request_for_cancel(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                    SELECT id, tg_id, amount, status, idempotency_key,
                           hold_done, refund_done, payout_ref,
                           created_at, updated_at, global_id,
                           (processing_idempotency_key IS NOT NULL
                            OR payout_ref IS NOT NULL
                            OR tx_hash IS NOT NULL) AS payout_started,
                           cancel_requested_at
                      FROM efhc_core.withdraw_requests
                     WHERE id = :request_id
                       AND global_id = :global_id
                     FOR UPDATE
                    """
        ),
        params,
    )


async def mark_cancel_requested(
    db: AsyncSession, params: dict[str, Any]
):
    (
        "Persist the owner's intent without releasing an ambiguous "
        'payout.'
    )
    return await db.execute(
        text(
            
                '\n        UPDATE efhc_core.withdraw_requests\n        '
                '   SET cancel_requested_at = '
                'COALESCE(cancel_requested_at, now()),\n               '
                'updated_at = CASE WHEN cancel_requested_at IS NULL '
                'THEN now() ELSE updated_at END\n         WHERE id = '
                ':request_id AND global_id = :global_id AND status = '
                "'PENDING'\n        RETURNING id, tg_id, amount, "
                'status, idempotency_key,\n                  '
                'hold_done, refund_done, payout_ref, created_at, '
                'updated_at,\n                  global_id, '
                'cancel_requested_at\n        '
            
        ),
        params,
    )


async def list_ready_requested_cancellations(
    db: AsyncSession, *, limit: int
):
    return await db.execute(
        text(
            
                '\n        SELECT id, global_id FROM '
                'efhc_core.withdraw_requests\n         WHERE status = '
                "'PENDING' AND cancel_requested_at IS NOT NULL\n       "
                '    AND processing_idempotency_key IS NULL AND '
                'payout_ref IS NULL AND tx_hash IS NULL\n         '
                'ORDER BY cancel_requested_at, id LIMIT :lim\n        '
            
        ),
        {"lim": limit},
    )


async def read_payout_cancel_review(db: AsyncSession, *, limit: int):
    return await db.execute(
        text(
            
                '\n        SELECT id, count(*) OVER () AS total\n      '
                '    FROM efhc_core.withdraw_requests\n         WHERE '
                "status = 'PENDING'\n           AND "
                '(processing_idempotency_key IS NOT NULL OR payout_ref '
                'IS NOT NULL OR tx_hash IS NOT NULL)\n           AND '
                '((cancel_requested_at IS NOT NULL AND '
                "cancel_requested_at <= now() - interval '45 "
                "minutes')\n                OR updated_at <= now() - "
                "interval '45 minutes')\n         ORDER BY id LIMIT "
                ':lim\n        '
            
        ),
        {"lim": limit},
    )


async def mark_canceled(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                        UPDATE efhc_core.withdraw_requests
                           SET status = :status,
                               processed_at = NOW() AT TIME ZONE 'UTC',
                               updated_at = now()
                         WHERE id = :request_id
                           AND global_id = :global_id
                           AND status = :pending
                           AND processing_idempotency_key IS NULL
                           AND payout_ref IS NULL
                           AND tx_hash IS NULL
                        RETURNING
                          id, tg_id, amount, status, idempotency_key,
                          hold_done, refund_done, payout_ref,
                          created_at, updated_at, global_id
                        """
        ),
        params,
    )


async def mark_cancel_refunded(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                    UPDATE efhc_core.withdraw_requests
                       SET refund_done = TRUE, updated_at = now()
                     WHERE id = :request_id
                       AND global_id = :global_id
                       AND status = :status
                    RETURNING
                      id, tg_id, amount, status, idempotency_key,
                      hold_done, refund_done, payout_ref,
                      created_at, updated_at, global_id
                    """
        ),
        params,
    )


async def mark_approved_paid(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
        UPDATE efhc_core.withdraw_requests
           SET status       = :st,
               processed_at = NOW() AT TIME ZONE 'UTC',
               updated_at   = now()
         WHERE id = :rid
           AND status = :pending
           AND created_at > :execution_cutoff
        RETURNING
          id,
          tg_id,
          amount,
          status,
          idempotency_key AS idempotency_key,
          hold_done,
          refund_done,
          payout_ref,
          created_at,
          updated_at
        """
        ),
        params,
    )


async def lock_rejection_request(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            SELECT
              id,
              tg_id,
              amount,
              status,
              idempotency_key AS idempotency_key,
              hold_done,
              refund_done,
              payout_ref,
              created_at,
              updated_at,
              global_id
            FROM efhc_core.withdraw_requests
            WHERE id = :rid
            FOR UPDATE
            """
        ),
        params,
    )


async def mark_rejected(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                UPDATE efhc_core.withdraw_requests
                   SET status       = :st,
                       processed_at = NOW() AT TIME ZONE 'UTC',
                       updated_at   = now()
                 WHERE id = :rid
                   AND status = :pending
                RETURNING
                  id,
                  tg_id,
                  amount,
                  status,
                  idempotency_key AS idempotency_key,
                  hold_done,
                  refund_done,
                  payout_ref,
                  created_at,
                  updated_at,
                  global_id
                """
        ),
        params,
    )


async def mark_rejection_refunded(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
            UPDATE efhc_core.withdraw_requests
               SET refund_done = TRUE,
                   updated_at  = now()
             WHERE id = :rid
               AND status = :st
            RETURNING
              id,
              tg_id,
              amount,
              status,
              idempotency_key AS idempotency_key,
              hold_done,
              refund_done,
              payout_ref,
              created_at,
              updated_at,
              global_id
            """
        ),
        params,
    )


async def mark_paid(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
        UPDATE efhc_core.withdraw_requests
           SET status       = :st,
               payout_ref   = COALESCE(:pref, payout_ref),
               processed_at = NOW() AT TIME ZONE 'UTC',
               updated_at   = now()
         WHERE id = :rid
           AND status = :pending
           AND created_at > :execution_cutoff
        RETURNING
          id,
          tg_id,
          amount,
          status,
          idempotency_key AS idempotency_key,
          hold_done,
          refund_done,
          payout_ref,
          created_at,
          updated_at
        """
        ),
        params,
    )


async def list_pending_hold_repairs(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT id
                  FROM efhc_core.withdraw_requests
                 WHERE status = :st
                   AND hold_done = FALSE
                   AND created_at >= (now() - (:mins)::interval)
                 ORDER BY created_at ASC
                 LIMIT :lim
                """
        ),
        params,
    )


async def lock_pending_hold_repair(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n                            SELECT id, tg_id, '
                'amount, status,\n                                   '
                'idempotency_key, hold_done, refund_done,\n            '
                '                       payout_ref, created_at, '
                'updated_at,\n                                   '
                'global_id\n                              FROM '
                'efhc_core.withdraw_requests\n                         '
                '    WHERE id = :rid\n                             FOR '
                'UPDATE\n                            '
            
        ),
        params,
    )


async def mark_repaired_hold(db: AsyncSession, params: dict[str, Any]):
    return await db.execute(
        text(
            """
                            UPDATE efhc_core.withdraw_requests
                               SET hold_done = TRUE,
                                   updated_at = now()
                             WHERE id = :rid
                               AND status = :st
                               AND hold_done = FALSE
                            """
        ),
        params,
    )


async def list_pending_refund_repairs(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT id
                  FROM efhc_core.withdraw_requests
                 WHERE (status = :st1 OR status = :st2)
                   AND hold_done = TRUE
                   AND refund_done = FALSE
                   AND updated_at >= (now() - (:mins)::interval)
                 ORDER BY updated_at ASC
                 LIMIT :lim
                """
        ),
        params,
    )


async def lock_pending_refund_repair(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            
                '\n                            SELECT id, tg_id, '
                'amount, status,\n                                   '
                'idempotency_key, hold_done, refund_done,\n            '
                '                       payout_ref, created_at, '
                'updated_at,\n                                   '
                'global_id\n                              FROM '
                'efhc_core.withdraw_requests\n                         '
                '    WHERE id = :rid\n                             FOR '
                'UPDATE\n                            '
            
        ),
        params,
    )


async def mark_repaired_refund(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                            UPDATE efhc_core.withdraw_requests
                               SET refund_done = TRUE,
                                   updated_at = now()
                             WHERE id = :rid
                               AND (status = :st1 OR status = :st2)
                               AND hold_done = TRUE
                               AND refund_done = FALSE
                            """
        ),
        params,
    )


async def read_request(
    db: AsyncSession, *, request_id: int, global_id: int | None
):
    if global_id is None:
        query = text(
            
                '\n            SELECT id, tg_id, amount, status, '
                'idempotency_key,\n                   hold_done, '
                'refund_done, payout_ref,\n                   '
                'created_at, updated_at, global_id, '
                'cancel_requested_at\n              FROM '
                'efhc_core.withdraw_requests\n             WHERE id = '
                ':request_id\n            '
            
        )
        params: dict[str, Any] = {"request_id": int(request_id)}
    else:
        query = text(
            
                '\n            SELECT id, tg_id, amount, status, '
                'idempotency_key,\n                   hold_done, '
                'refund_done, payout_ref,\n                   '
                'created_at, updated_at, global_id, '
                'cancel_requested_at\n              FROM '
                'efhc_core.withdraw_requests\n             WHERE id = '
                ':request_id\n               AND global_id = '
                ':global_id\n            '
            
        )
        params = {
            "request_id": int(request_id),
            "global_id": int(global_id),
        }
    return (await db.execute(query, params)).fetchone()


async def read_admin_whitelist(db: AsyncSession, gid: int):
    q = select(AdminWhitelist.id).where(
        AdminWhitelist.global_id == gid,
        AdminWhitelist.is_active.is_(True),
    )
    return await db.execute(q)


async def ensure_idempotency(
    db: AsyncSession,
    *,
    schema: str,
    k: str,
    sc: str | None,
    fp: str | None,
    actor_global_id: int,
    admin_id: int | None,
):
    sql = text(
        "\n".join(
            [
                "INSERT INTO " + schema + ".idempotency_key",
                "(key, scope, request_fingerprint, "
                "global_id, admin_id, expires_at)",
                "VALUES (:k, :sc, :fp, :global_id, :admin_id, "
                "timezone('utc', now()) + interval '180 days')",
                "ON CONFLICT (key) DO NOTHING",
            ]
        )
    )
    await db.execute(
        sql,
        {
            "k": k,
            "sc": sc,
            "fp": fp,
            "global_id": int(actor_global_id),
            "admin_id": (None if admin_id is None else int(admin_id)),
        },
    )


async def lock_idempotency(
    db: AsyncSession, k: str
) -> IdempotencyKey | None:
    stmt = (
        select(IdempotencyKey)
        .where(IdempotencyKey.key == k)
        .with_for_update()
    )
    res = await db.execute(stmt)
    return res.scalars().first()


async def mark_idempotency_used(
    db: AsyncSession,
    *,
    schema: str,
    k: str,
    response_code: int,
    payload_json: str,
):
    sql = text(
        "\n".join(
            [
                "UPDATE " + schema + ".idempotency_key",
                "   SET used = true,",
                "       response_code = :rc,",
                "       response_payload_json = CAST(:pj AS jsonb)",
                " WHERE key = :k",
            ]
        )
    )
    await db.execute(
        sql,
        {"k": k, "rc": int(response_code), "pj": payload_json},
    )


async def lock_approval_request(db: AsyncSession, rid: int):
    lock_q = text(
        "\n".join(
            [
                "SELECT id,status,created_at FROM",
                " efhc_core.withdraw_requests",
                "WHERE id = :rid",
                "FOR UPDATE",
            ]
        )
    )
    return await db.execute(lock_q, {"rid": rid})


async def read_owner_requests(
    db: AsyncSession,
    *,
    global_id: int,
    limit: int,
    status_filter: str | None,
    c_ts: datetime | None,
    c_id: int | None,
):
    base = """
        SELECT
          id, tg_id, amount, status, idempotency_key,
          hold_done, refund_done, payout_ref,
          created_at, updated_at, global_id, cancel_requested_at
          FROM efhc_core.withdraw_requests
         WHERE global_id = :global_id AND status <> 'CANCELED'
        """
    params: dict[str, Any] = {
        "global_id": int(global_id),
        "lim": int(limit),
    }

    if status_filter:
        base += " AND status = :sf"
        params["sf"] = str(status_filter)

    if c_ts is not None and c_id is not None:
        base += (
            " AND ((created_at > :c_ts) "
            "OR (created_at = :c_ts AND id > :c_id))"
        )
        params["c_ts"] = c_ts.astimezone(UTC)
        params["c_id"] = int(c_id)

    base += " ORDER BY created_at ASC, id ASC LIMIT :lim"

    r = await db.execute(text(base), params)
    return r.fetchall()
