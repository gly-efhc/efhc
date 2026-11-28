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
        """
        with
        ton as (
          select
            count(*)::bigint as total,
            count(*) filter (
              where status like 'error_%'
            )::bigint as errors
          from efhc_core.ton_inbox_logs
        ),
        transfers as (
          select
            count(*)::bigint as total,
            count(*) filter (
              where meta like '%processed_with_deficit%'
            )::bigint as deficit
          from efhc_core.efhc_transfers_log
        ),
        users_count as (
          select
            count(*)::bigint as total_users,
            coalesce(
              sum(case when is_active then 1 else 0 end),
              0
            )::bigint as active_users,
            coalesce(
              sum(case when is_active then 0 else 1 end),
              0
            )::bigint as inactive_users
          from efhc_core.users
        ),
        panels as (
          select
            count(*)::bigint as total_cnt,
            coalesce(
              sum(case when is_active then 1 else 0 end),
              0
            )::bigint as active_cnt,
            coalesce(
              sum(case when is_active then 0 else 1 end),
              0
            )::bigint as archived_cnt
          from efhc_core.panels
         where coalesce(meta ->> 'protectively_voided', 'false') <> 'true'
        ),
        purchase_debits as (
          select
            coalesce(sum(amount), 0)::numeric as total_paid,
            coalesce(
              sum(amount) filter (where balance_type = 'main'),
              0
            )::numeric as total_paid_main,
            coalesce(
              sum(amount) filter (where balance_type = 'bonus'),
              0
            )::numeric as total_paid_bonus
          from efhc_core.efhc_transfers_log
          where reason in (
            'panel_purchase',
            'panel_activation',
            'panel_reactivation'
          )
            and direction = 'debit'
        ),
        protective_voids as (
          select
            coalesce(
              sum(
                coalesce((event ->> 'original_payment_bonus')::numeric, 0)
                + coalesce((event ->> 'original_payment_main')::numeric, 0)
              ),
              0
            )::numeric as voided_total,
            coalesce(
              sum(coalesce((event ->> 'original_payment_main')::numeric, 0)),
              0
            )::numeric as voided_main,
            coalesce(
              sum(coalesce((event ->> 'original_payment_bonus')::numeric, 0)),
              0
            )::numeric as voided_bonus
          from efhc_core.panels p
          cross join lateral jsonb_array_elements(
            case
              when jsonb_typeof(p.meta -> 'protective_events') = 'array'
                then p.meta -> 'protective_events'
              else '[]'::jsonb
            end
          ) as event
          where event ->> 'op' = 'protective_deactivate'
        ),
        purchase as (
          select
            (purchase_debits.total_paid - protective_voids.voided_total)::numeric as total_paid,
            (purchase_debits.total_paid_main - protective_voids.voided_main)::numeric as total_paid_main,
            (purchase_debits.total_paid_bonus - protective_voids.voided_bonus)::numeric as total_paid_bonus
          from purchase_debits
          cross join protective_voids
        ),
        users_totals as (
          select
            coalesce(sum(main_balance), 0)::numeric as total_main,
            coalesce(sum(bonus_balance), 0)::numeric as total_bonus,
            coalesce(
              sum(total_generated_kwh),
              0
            )::numeric as total_generated,
            coalesce(
              sum(exchanged_kwh_total),
              0
            )::numeric as total_exchanged
          from efhc_core.users
        ),
        bank as (
          select coalesce(balance, 0)::numeric as bank_total
          from efhc_core.bank_balance
          where key = 'EFHC_MAIN'
          limit 1
        ),
        ref_bonus as (
          select
            coalesce(sum(amount), 0)::numeric as total_ref_bonus
          from efhc_core.efhc_transfers_log
          where reason in (
            'referral_active_unit',
            'referral_level_bonus'
          )
        ),
        withdraw_bonus as (
          select
            coalesce(
              sum(amount),
              0
            )::numeric as total_withdraw_bonus
          from efhc_core.efhc_transfers_log
          where reason like 'withdraw%'
            and balance_type = 'bonus'
        )
        select
          ton.total as ton_inbox_total,
          ton.errors as ton_inbox_errors,
          transfers.total as efhc_transfers_total,
          transfers.deficit as efhc_transfers_deficit,
          users_count.total_users,
          users_count.active_users,
          users_count.inactive_users,
          panels.total_cnt as panels_total_bought,
          panels.active_cnt as panels_total_active,
          panels.archived_cnt as panels_total_archived,
          purchase.total_paid,
          purchase.total_paid_main,
          purchase.total_paid_bonus,
          users_totals.total_generated,
          users_totals.total_exchanged,
          users_totals.total_main,
          users_totals.total_bonus,
          coalesce(bank.bank_total, 0)::numeric as bank_total,
          ref_bonus.total_ref_bonus,
          withdraw_bonus.total_withdraw_bonus
        from ton
        cross join transfers
        cross join users_count
        cross join panels
        cross join purchase
        cross join users_totals
        cross join ref_bonus
        cross join withdraw_bonus
        left join bank on true
        """
    )
    row = (await db.execute(overview_q)).mappings().first()
    return row
