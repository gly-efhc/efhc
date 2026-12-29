from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_LEDGER_META_JSON = """
    CASE WHEN pg_input_is_valid(ledger.meta, 'jsonb')
         THEN CAST(ledger.meta AS jsonb) END
"""


async def read_bank_user_transfers(
    db: AsyncSession,
    *,
    schema: str,
    bank_entity: str,
    global_id: int | None,
    limit: int,
    offset: int,
    sort_desc: bool,
):
    params: dict[str, Any] = {
        "bank_entity": bank_entity,
        "limit": limit,
        "offset": offset,
    }
    where = (
        'ledger.global_id IS NOT NULL OR ledger.system_entity = '
        ':bank_entity'
    )
    if global_id is not None:
        where = f"""
            ledger.global_id = :global_id
            OR (
                ledger.global_id IS NULL
                AND ledger.system_entity = :bank_entity
                AND ({_LEDGER_META_JSON})->>'mirror_for_global_id'
                    IN (:global_id_text, :global_id_external)
            )
        """
        params.update(
            global_id=global_id,
            global_id_text=str(global_id),
            global_id_external=f"{global_id:010d}",
        )
    order = "DESC" if sort_desc else "ASC"
    query = text(
        '\n'
        '        SELECT id, tg_id, global_id, system_entity, amount, '
        'direction, reason,\n'
        '               created_at, meta\n'
        '          FROM '
        f"""{schema}"""
        '.efhc_transfers_log AS ledger\n'
        '         WHERE '
        f"""{where}"""
        '\n'
        '         ORDER BY id '
        f"""{order}"""
        '\n'
        '         LIMIT :limit OFFSET :offset\n'
        '    '
    )
    return await db.execute(query, params)


async def lock_transfer_for_rollback(
    db: AsyncSession, params: dict[str, Any]
):
    return await db.execute(
        text(
            """
                SELECT id, global_id, system_entity, amount, direction,
                       balance_type, reason, idempotency_key, meta
                  FROM efhc_core.efhc_transfers_log
                 WHERE id = :txid
                 FOR UPDATE
                """
        ),
        params,
    )


async def read_rollback_transfer(
    db: AsyncSession,
    *,
    global_id: int,
    transfer_log_id: int,
    compensation_idk: str,
):
    query = text(
        '\n'
        '        SELECT id, amount, direction, balance_type, '
        'idempotency_key, meta\n'
        '          FROM efhc_core.efhc_transfers_log AS ledger\n'
        '         CROSS JOIN LATERAL (SELECT '
        f"""{_LEDGER_META_JSON}"""
        ' AS metadata) AS parsed\n'
        '         WHERE global_id = :global_id\n'
        '           AND system_entity IS NULL\n'
        '           AND (\n'
        '               idempotency_key = :compensation_idk\n'
        "               OR parsed.metadata->'rollback_of_transfer_log_i"
        "d'\n"
        '                   = to_jsonb(CAST(:transfer_log_id AS '
        'bigint))\n'
        "               OR starts_with(parsed.metadata->>'admin_reason'"
        ', :legacy_prefix)\n'
        '           )\n'
        '         ORDER BY id ASC\n'
        '         LIMIT 1\n'
        '    '
    )
    return await db.execute(
        query,
        {
            "global_id": global_id,
            "transfer_log_id": transfer_log_id,
            "compensation_idk": compensation_idk,
            "legacy_prefix": f"ROLLBACK:{transfer_log_id}|",
        },
    )
