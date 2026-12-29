from __future__ import annotations

from app.models.user_models import User
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def read_transfer_owner(db: AsyncSession, *, global_id: int):
    row = await db.execute(
        select(
            User.global_id,
            User.main_balance,
            User.bonus_balance,
        ).where(User.global_id == global_id)
    )
    owner_row = row.fetchone()
    return owner_row


async def read_overview(db: AsyncSession):
    await db.execute(text("SET LOCAL statement_timeout = '500ms'"))
    overview_q = text(
        
            '\n        with\n        ton as (\n          select\n      '
            '      count(*)::bigint as total,\n            count(*) '
            "filter (\n              where status like 'error_%'\n     "
            '       )::bigint as errors\n          from '
            'efhc_core.ton_inbox_logs\n        ),\n        transfers '
            'as (\n          select\n            count(*)::bigint as '
            'total,\n            count(*) filter (\n              '
            "where meta like '%processed_with_deficit%'\n            "
            ')::bigint as deficit\n          from '
            'efhc_core.efhc_transfers_log\n        ),\n        '
            'users_count as (\n          select\n            '
            'count(*)::bigint as total_users,\n            coalesce(\n '
            '             sum(case when is_active then 1 else 0 end),\n'
            '              0\n            )::bigint as active_users,\n '
            '           coalesce(\n              sum(case when '
            'is_active then 0 else 1 end),\n              0\n          '
            '  )::bigint as inactive_users\n          from '
            'efhc_core.users\n        ),\n        panels as (\n        '
            '  select\n            count(*)::bigint as total_cnt,\n    '
            '        coalesce(\n              sum(case when is_active '
            'then 1 else 0 end),\n              0\n            '
            ')::bigint as active_cnt,\n            coalesce(\n         '
            '     sum(case when is_active then 0 else 1 end),\n        '
            '      0\n            )::bigint as archived_cnt\n          '
            'from efhc_core.panels\n         where coalesce(meta ->> '
            "'protectively_voided', 'false') <> 'true'\n        ),\n   "
            '     purchase as (\n          select\n            '
            'coalesce(sum(amount), 0)::numeric as total_paid,\n        '
            '    coalesce(\n              sum(amount) filter (where '
            "balance_type = 'main'),\n              0\n            "
            ')::numeric as total_paid_main,\n            coalesce(\n   '
            '           sum(amount) filter (where balance_type = '
            "'bonus'),\n              0\n            )::numeric as "
            'total_paid_bonus\n          from '
            'efhc_core.efhc_transfers_log\n          where reason in '
            "(\n            'panel_purchase',\n            "
            "'panel_activation',\n            'panel_reactivation',\n  "
            "          'panel_protective_reversal'\n          )\n      "
            "      and direction = 'debit'\n            and global_id "
            'is not null and system_entity is null\n        ),\n       '
            ' users_totals as (\n          select\n            '
            'coalesce(sum(main_balance), 0)::numeric as total_main,\n  '
            '          coalesce(sum(bonus_balance), 0)::numeric as '
            'total_bonus,\n            coalesce(\n              '
            'sum(total_generated_kwh),\n              0\n            '
            ')::numeric as total_generated,\n            coalesce(\n   '
            '           sum(exchanged_kwh_total),\n              0\n   '
            '         )::numeric as total_exchanged\n          from '
            'efhc_core.users\n        ),\n        bank as (\n          '
            'select coalesce(balance, 0)::numeric as bank_total\n      '
            '    from efhc_core.bank_balance\n          where key = '
            "'EFHC_MAIN'\n          limit 1\n        ),\n        "
            'ref_bonus as (\n          select\n            '
            'coalesce(sum(amount), 0)::numeric as total_ref_bonus\n    '
            '      from efhc_core.efhc_transfers_log\n          where '
            "reason in (\n            'referral_active_unit',\n        "
            "    'referral_level_bonus'\n          )\n        ),\n     "
            '   withdraw_bonus as (\n          select\n            '
            'coalesce(\n              sum(amount),\n              0\n  '
            '          )::numeric as total_withdraw_bonus\n          '
            'from efhc_core.efhc_transfers_log\n          where reason '
            "like 'withdraw%'\n            and balance_type = 'bonus'\n"
            '        )\n        select\n          ton.total as '
            'ton_inbox_total,\n          ton.errors as '
            'ton_inbox_errors,\n          transfers.total as '
            'efhc_transfers_total,\n          transfers.deficit as '
            'efhc_transfers_deficit,\n          '
            'users_count.total_users,\n          '
            'users_count.active_users,\n          '
            'users_count.inactive_users,\n          panels.total_cnt '
            'as panels_total_bought,\n          panels.active_cnt as '
            'panels_total_active,\n          panels.archived_cnt as '
            'panels_total_archived,\n          purchase.total_paid,\n  '
            '        purchase.total_paid_main,\n          '
            'purchase.total_paid_bonus,\n          '
            'users_totals.total_generated,\n          '
            'users_totals.total_exchanged,\n          '
            'users_totals.total_main,\n          '
            'users_totals.total_bonus,\n          '
            'coalesce(bank.bank_total, 0)::numeric as bank_total,\n    '
            '      ref_bonus.total_ref_bonus,\n          '
            'withdraw_bonus.total_withdraw_bonus,\n          (select '
            'count(*)::bigint\n             from '
            'efhc_core.withdraw_requests\n            where status = '
            "'PENDING') as withdrawals_waiting,\n          (select "
            'count(*)::bigint\n             from '
            "efhc_core.shop_orders\n            where type = 'NFT'\n   "
            "           and status = 'PAID_PENDING_MANUAL') as "
            'vip_nft_waiting\n        from ton\n        cross join '
            'transfers\n        cross join users_count\n        cross '
            'join panels\n        cross join purchase\n        cross '
            'join users_totals\n        cross join ref_bonus\n        '
            'cross join withdraw_bonus\n        left join bank on '
            'true\n        '
        
    )
    row = (await db.execute(overview_q)).mappings().first()
    return row
