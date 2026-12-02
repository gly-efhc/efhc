from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_SOURCE_SQL = text(
    """
    with
    bank as (
      select coalesce(max(balance) filter (where key = 'EFHC_MAIN'), 0)::numeric as reserve
      from efhc_core.bank_balance
    ),
    users_totals as (
      select
        coalesce(sum(main_balance), 0)::numeric as users_main,
        coalesce(sum(bonus_balance), 0)::numeric as users_bonus,
        coalesce(sum(exchanged_kwh_total), 0)::numeric as converted
      from efhc_core.users
    ),
    panels_totals as (
      select
        coalesce(sum(generated_kwh), 0)::numeric as generated,
        coalesce(sum(generated_kwh) filter (where not is_active or is_archived), 0)::numeric as fixed_generated,
        count(*) filter (where not is_active or is_archived)::bigint as fixed_population
      from efhc_core.panels
      where coalesce(meta ->> 'protectively_voided', 'false') <> 'true'
    ),
    panel_cashflow as (
      select
        coalesce(sum(amount), 0)::numeric as activation_spent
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
        )::numeric as voided_spent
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
    supply as (
      select
        coalesce(sum(amount) filter (
          where system_entity = 'BANK_EFHC' and reason = 'admin_bank_mint'
        ), 0)::numeric as minted,
        coalesce(sum(amount) filter (
          where system_entity = 'BANK_EFHC' and reason = 'admin_bank_burn'
        ), 0)::numeric as burned
      from efhc_core.efhc_transfers_log
    )
    select
      trunc(bank.reserve * 100000000)::bigint as reserve_efhc_d8,
      trunc(users_totals.users_main * 100000000)::bigint as users_main_efhc_d8,
      trunc(users_totals.users_bonus * 100000000)::bigint as users_bonus_efhc_d8,
      trunc((panel_cashflow.activation_spent - protective_voids.voided_spent) * 100000000)::bigint as panel_spent_efhc_d8,
      trunc(panels_totals.generated * 100000000)::bigint as generated_kwh_d8,
      trunc(users_totals.converted * 100000000)::bigint as converted_kwh_d8,
      trunc(panels_totals.fixed_generated * 100000000)::bigint as fixed_generated_kwh_d8,
      panels_totals.fixed_population as fixed_population,
      trunc(supply.minted * 100000000)::bigint as minted_efhc_d8,
      trunc(supply.burned * 100000000)::bigint as burned_efhc_d8
    from bank
    cross join users_totals
    cross join panels_totals
    cross join panel_cashflow
    cross join protective_voids
    cross join supply
    """
)

_UPSERT_SQL = text(
    """
    insert into efhc_core.bank_metrics_snapshot (
      id,
      reserve_efhc_d8, circulation_efhc_d8, users_main_efhc_d8,
      users_bonus_efhc_d8, actual_mass_efhc_d8, panel_spent_efhc_d8,
      generated_kwh_d8, new_obligations_efhcm_d8,
      fixed_obligations_efhcm_d8, converted_kwh_d8, pending_kwh_d8,
      expected_supply_efhc_d8, integrity_delta_efhc_d8,
      reserve_pct_d8, circulation_pct_d8, new_obligations_pct_d8,
      users_main_pct_d8, users_bonus_pct_d8, actual_mass_pct_d8,
      fixed_obligations_pct_d8, panel_spent_pct_d8, generated_pct_d8,
      converted_pct_d8, pending_pct_d8, integrity_pct_d8, updated_at
    ) values (
      1,
      :reserve_efhc_d8, :circulation_efhc_d8, :users_main_efhc_d8,
      :users_bonus_efhc_d8, :actual_mass_efhc_d8, :panel_spent_efhc_d8,
      :generated_kwh_d8, :new_obligations_efhcm_d8,
      :fixed_obligations_efhcm_d8, :converted_kwh_d8, :pending_kwh_d8,
      :expected_supply_efhc_d8, :integrity_delta_efhc_d8,
      :reserve_pct_d8, :circulation_pct_d8, :new_obligations_pct_d8,
      :users_main_pct_d8, :users_bonus_pct_d8, :actual_mass_pct_d8,
      :fixed_obligations_pct_d8, :panel_spent_pct_d8, :generated_pct_d8,
      :converted_pct_d8, :pending_pct_d8, :integrity_pct_d8,
      timezone('utc', now())
    )
    on conflict (id) do update set
      reserve_efhc_d8 = excluded.reserve_efhc_d8,
      circulation_efhc_d8 = excluded.circulation_efhc_d8,
      users_main_efhc_d8 = excluded.users_main_efhc_d8,
      users_bonus_efhc_d8 = excluded.users_bonus_efhc_d8,
      actual_mass_efhc_d8 = excluded.actual_mass_efhc_d8,
      panel_spent_efhc_d8 = excluded.panel_spent_efhc_d8,
      generated_kwh_d8 = excluded.generated_kwh_d8,
      new_obligations_efhcm_d8 = excluded.new_obligations_efhcm_d8,
      fixed_obligations_efhcm_d8 = excluded.fixed_obligations_efhcm_d8,
      converted_kwh_d8 = excluded.converted_kwh_d8,
      pending_kwh_d8 = excluded.pending_kwh_d8,
      expected_supply_efhc_d8 = excluded.expected_supply_efhc_d8,
      integrity_delta_efhc_d8 = excluded.integrity_delta_efhc_d8,
      reserve_pct_d8 = excluded.reserve_pct_d8,
      circulation_pct_d8 = excluded.circulation_pct_d8,
      new_obligations_pct_d8 = excluded.new_obligations_pct_d8,
      users_main_pct_d8 = excluded.users_main_pct_d8,
      users_bonus_pct_d8 = excluded.users_bonus_pct_d8,
      actual_mass_pct_d8 = excluded.actual_mass_pct_d8,
      fixed_obligations_pct_d8 = excluded.fixed_obligations_pct_d8,
      panel_spent_pct_d8 = excluded.panel_spent_pct_d8,
      generated_pct_d8 = excluded.generated_pct_d8,
      converted_pct_d8 = excluded.converted_pct_d8,
      pending_pct_d8 = excluded.pending_pct_d8,
      integrity_pct_d8 = excluded.integrity_pct_d8,
      updated_at = excluded.updated_at
    returning *
    """
)


async def set_snapshot_statement_timeout(db: AsyncSession) -> None:
    await db.execute(text("SET LOCAL statement_timeout = '1500ms'"))


async def read_snapshot_source(db: AsyncSession):
    return (await db.execute(_SOURCE_SQL)).mappings().one()


async def upsert_snapshot(db: AsyncSession, metrics: dict[str, int]):
    return (await db.execute(_UPSERT_SQL, metrics)).mappings().one()
