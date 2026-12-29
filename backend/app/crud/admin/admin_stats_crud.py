from __future__ import annotations

from app.models.bank_balance_models import KEY_MAIN, BankBalance
from app.models.referral_models import ReferralLink
from app.models.transactions_models import EfhcTransferLog
from sqlalchemy import func, select, text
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
                select(BankBalance.balance).where(
                    BankBalance.key == KEY_MAIN,
                ),
            )


async def panel_counts(db: AsyncSession):
    q = (
        
            'SELECT\n  SUM(CASE WHEN is_active THEN 1 ELSE 0 END) AS '
            'active_cnt,\n  SUM(CASE WHEN is_active THEN 0 ELSE 1 END) '
            'AS inactive_cnt\nFROM efhc_core.panels\nWHERE '
            "COALESCE(meta ->> 'protectively_voided', 'false') <> "
            "'true'"
        
    )
    return await db.execute(text(q))


async def panel_top(db: AsyncSession):
    return await db.execute(
                text(
                    
                        '\n            SELECT global_id, COUNT(1) AS '
                        'c\n                    FROM efhc_core.panels\n'
                        '                    WHERE is_active = TRUE\n  '
                        '                    AND COALESCE(meta ->> '
                        "'protectively_voided', 'false') <> 'true'\n   "
                        '                 GROUP BY global_id\n         '
                        '           ORDER BY c DESC\n                  '
                        '  LIMIT 20'
                    
                )
            )


async def referral_count(db: AsyncSession):
    return await db.execute(
        select(func.count(ReferralLink.id).label("cnt"))
    )


def _referral_payment_filter(reason: str):
    return (
        EfhcTransferLog.reason == reason,
        EfhcTransferLog.direction == "credit",
        EfhcTransferLog.balance_type == "bonus",
        EfhcTransferLog.global_id.is_not(None),
        EfhcTransferLog.system_entity.is_(None),
    )


async def direct_bonus(db: AsyncSession):
    return await db.execute(
        select(func.coalesce(func.sum(EfhcTransferLog.amount), 0)
               .label("total_direct"))
        .where(*_referral_payment_filter("referral_active_unit"))
    )


async def threshold_bonus(db: AsyncSession):
    return await db.execute(
        select(func.coalesce(func.sum(EfhcTransferLog.amount), 0)
               .label("total_threshold"))
        .where(*_referral_payment_filter("referral_level_bonus"))
    )


async def stream_threshold_payment_metadata(db: AsyncSession):
    return await db.stream_scalars(
        select(EfhcTransferLog.meta)
        .where(*_referral_payment_filter("referral_level_bonus"))
        .execution_options(yield_per=500)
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
