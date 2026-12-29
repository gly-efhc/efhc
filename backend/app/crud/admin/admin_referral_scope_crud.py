from __future__ import annotations

from app.models.referral_models import ReferralLink
from app.models.transactions_models import EfhcTransferLog
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession


def _selected_summary_stats_statement(global_id: int):
    return select(
        func.count()
        .filter(ReferralLink.activated_at.is_not(None))
        .label("active_count"),
        func.count()
        .filter(ReferralLink.activated_at.is_(None))
        .label("inactive_count"),
        func.max(ReferralLink.created_at).label("last_invited_at"),
    ).where(ReferralLink.inviter_global_id == int(global_id))


def _selected_bonus_statement(global_id: int):
    (
        'Preserve admin_summary bonus semantics, but scope to one '
        'owner in SQL.'
    )

    return select(
        func.coalesce(func.sum(EfhcTransferLog.amount), 0)
    ).where(
        EfhcTransferLog.global_id == int(global_id),
        EfhcTransferLog.direction == "credit",
        EfhcTransferLog.balance_type == "bonus",
        EfhcTransferLog.reason.in_(
            ["referral_active_unit", "referral_level_bonus"]
        ),
    )


def _selected_logs_statement(
    global_id: int,
    *,
    after_id: int | None,
    limit: int,
):
    stmt = select(
        ReferralLink.id,
        ReferralLink.invitee_global_id,
        ReferralLink.created_at,
        ReferralLink.activated_at,
        ReferralLink.unit_reward_no,
    ).where(ReferralLink.inviter_global_id == int(global_id))
    if after_id is not None:
        stmt = stmt.where(ReferralLink.id < int(after_id))
    return stmt.order_by(desc(ReferralLink.id)).limit(int(limit) + 1)


async def read_summary_stats(db: AsyncSession, *, owner: int):
    row = (
        await db.execute(_selected_summary_stats_statement(owner))
    ).one()
    return row


async def read_total_bonus(db: AsyncSession, *, owner: int):
    total_bonus = (
        await db.execute(_selected_bonus_statement(owner))
    ).scalar() or 0
    return total_bonus


async def read_logs(
    db: AsyncSession,
    *,
    owner: int,
    after_id: int | None,
    row_limit: int,
):
    rows = (
        await db.execute(
            _selected_logs_statement(
                owner,
                after_id=after_id,
                limit=row_limit,
            )
        )
    ).all()

    return rows
