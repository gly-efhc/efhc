from __future__ import annotations

from app.models.bank_balance_models import KEY_MAIN, BankBalance
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession


async def user_totals(db: AsyncSession):
    return await db.execute(
                text(
                    """
                select
                  coalesce(sum(main_balance), 0)::numeric as total_main,
                  coalesce(
                      sum(bonus_balance),
                      0
                  )::numeric as total_bonus,
                  coalesce(
                      sum(available_kwh),
                      0
                  )::numeric as total_avail_kwh,
                  coalesce(
                      sum(total_generated_kwh),
                      0
                  )::numeric as total_gen_kwh
                from efhc_core.users
                """
                )
            )


async def bank_balance(db: AsyncSession):
    return await db.execute(
                select(BankBalance.efhc_balance).where(
                    BankBalance.balance_key == KEY_MAIN,
                ),
            )


async def panel_counts(db: AsyncSession):
    q = (
        "SELECT\n"
        "  SUM(CASE WHEN is_active "
        "THEN 1 ELSE 0 END) AS active_cnt,\n"
        "  SUM(CASE WHEN is_active "
        "THEN 0 ELSE 1 END) AS inactive_cnt\n"
        "FROM efhc_core.panels\n"
        "WHERE COALESCE(meta ->> 'protectively_voided', 'false') <> 'true'"
    )
    return await db.execute(text(q))


async def panel_top(db: AsyncSession):
    return await db.execute(
                text(
                    """
            SELECT global_id, COUNT(1) AS c
                    FROM efhc_core.panels
                    WHERE is_active = TRUE
                      AND COALESCE(meta ->> 'protectively_voided', 'false') <> 'true'
                    GROUP BY global_id
                    ORDER BY c DESC
                    LIMIT 20"""
                )
            )


async def referral_count(db: AsyncSession):
    return await db.execute(
                text(
                    """
            SELECT COUNT(1) AS cnt
                    FROM {SCHEMA_REF}.ref_links"""
                )
            )


async def direct_bonus(db: AsyncSession):
    return await db.execute(
                text(
                    """
            SELECT COALESCE(SUM(amount), 0) AS total_direct
                    FROM efhc_core.efhc_transfers_log
                    WHERE reason = 'referral_active_unit'"""
                )
            )


async def threshold_bonus(db: AsyncSession):
    return await db.execute(
                text(
                    """
            SELECT COALESCE(SUM(amount), 0) AS total_threshold
                    FROM efhc_core.efhc_transfers_log
                    WHERE reason = 'referral_level_bonus'"""
                )
            )


async def threshold_counts(db: AsyncSession):
    return await db.execute(
                text(
                    """
            SELECT threshold, COUNT(1) AS cnt
                    FROM {SCHEMA_REF}.ref_threshold_rewards
                    GROUP BY threshold
                    ORDER BY threshold ASC"""
                )
            )


async def shop_totals(db: AsyncSession):
    return await db.execute(
                text(
                    """
            SELECT
                        COUNT(1) AS cnt,
                        COALESCE(SUM(efhc_equiv_amount), 0)
                            AS total_efhc
                    FROM efhc_core.shop_orders
                    WHERE status IN ('PAID', 'DELIVERED')"""
                )
            )


async def shop_breakdown(db: AsyncSession):
    return await db.execute(
                text(
                    """
            SELECT item_code, COUNT(1) AS cnt
                    FROM efhc_core.shop_orders
                    WHERE status IN ('PAID', 'DELIVERED')
                    GROUP BY item_code
                    ORDER BY cnt DESC"""
                )
            )


async def negative_counts(db: AsyncSession):
    return await db.execute(
                text(
                    """
            SELECT
                    SUM(
                        CASE WHEN main_balance < 0
                            THEN 1 ELSE 0 END
                    ) AS neg_main,
                    SUM(
                        CASE WHEN bonus_balance < 0
                            THEN 1 ELSE 0 END
                    ) AS neg_bonus,
                    SUM(
                        CASE WHEN available_kwh < 0
                            THEN 1 ELSE 0 END
                    ) AS neg_kwh
                FROM efhc_core.users"""
                )
            )


async def recomputed_user_totals(db: AsyncSession):
    return await db.execute(
                text(
                    """
            SELECT
                        COALESCE(SUM(main_balance), 0)   AS total_main,
                        COALESCE(SUM(bonus_balance), 0)  AS total_bonus
                    FROM efhc_core.users"""
                )
            )
