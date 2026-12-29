(
    'Административный обзор бонусных начислений по monetary SSOT.\n\n'
    'Денежная authority для totals/history — '
    '``efhc_core.efhc_transfers_log``.\nDomain/shadow logs '
    'используются только как evidence и не определяют сумму денег.\n'
)

from __future__ import annotations

from datetime import datetime
from typing import Literal, cast

from app.crud.admin import admin_bonus_crud as crud
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

BonusSource = Literal["tasks", "referrals", "manual"]
TASK_BONUS_KINDS = (
    "join_channel",
    "watch_ad",
    "visit",
    "partner_webapp",
    "partner_bot",
)


class AdminTaskBonusBreakdown(BaseModel):
    kind: str
    amount: str
    count: int


class AdminBonusSummary(BaseModel):
    """Суммарные начисления по действующим источникам бонусов."""

    total_amount: str
    tasks_amount: str
    referrals_amount: str
    manual_amount: str
    total_count: int
    tasks_count: int
    referrals_count: int
    manual_count: int
    task_breakdown: list[AdminTaskBonusBreakdown] = Field(
        default_factory=list
    )
    unclassified_task_amount: str = "0"
    unclassified_task_count: int = 0


class AdminBonusItem(BaseModel):
    """Одна запись человекопонятной истории бонусного начисления."""

    event_key: str
    source: BonusSource
    source_label: str
    global_id: str
    username: str | None = None
    amount: str
    reason: str
    created_at: str
    admin_global_id: str | None = None


class AdminBonusActivity(BaseModel):
    """Статистика и страница истории бонусных начислений."""

    ok: bool = True
    summary: AdminBonusSummary
    items: list[AdminBonusItem] = Field(default_factory=list)
    limit: int
    offset: int


_BONUS_SUMMARY_SQL = crud._BONUS_SUMMARY_SQL


_BONUS_ITEMS_SQL = crud._BONUS_ITEMS_SQL


class AdminBonusesService:
    """Read-only сервис активной истории бонусов."""

    @staticmethod
    def _filter_params(
        *,
        global_id: int | None,
        date_from: datetime | None,
        date_to: datetime | None,
    ) -> dict[str, object]:
        return {
            "global_id": int(global_id)
            if global_id is not None
            else None,
            "date_from": date_from,
            "date_to": date_to,
        }

    @classmethod
    async def list_activity(
        cls,
        db: AsyncSession,
        *,
        source: str = "all",
        global_id: int | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        limit: int = 100,
        offset: int = 0,
        summary_only: bool = False,
    ) -> AdminBonusActivity:
        (
            'Вернуть статистику и историю из активных источников '
            'бонусов.'
        )

        source_clean = str(source or "all").strip().lower()
        if source_clean not in {"all", "tasks", "referrals", "manual"}:
            raise ValueError("Неизвестный источник бонусов")

        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))
        params = cls._filter_params(
            global_id=global_id,
            date_from=date_from,
            date_to=date_to,
        )

        summary_row = (
            (await crud.read_activity_summary(db, params))
            .mappings()
            .one()
        )

        list_params = dict(params)
        list_params["source"] = source_clean
        list_params["limit"] = safe_limit
        list_params["offset"] = safe_offset

        # Aggregate-only analytics must not fetch any individual
        # transactions.
        rows = (
            []
            if summary_only
            else (await crud.read_activity_items(db, list_params))
            .mappings()
            .all()
        )

        labels = {
            "tasks": "Задания",
            "referrals": "Рефералы",
            "manual": "Администратор",
        }
        items: list[AdminBonusItem] = []
        for row in rows:
            row_source = str(row["source"])
            admin_global = row.get("admin_global_id")
            items.append(
                AdminBonusItem(
                    event_key=f"{row_source}:{int(row['event_id'])}",
                    source=cast(BonusSource, row_source),
                    source_label=labels[row_source],
                    global_id=f"{int(row['global_id']):010d}",
                    username=(
                        str(row["username"])
                        if row.get("username") is not None
                        else None
                    ),
                    amount=str(row["amount"]),
                    reason=str(row["reason"]),
                    created_at=row["created_at"].isoformat(),
                    admin_global_id=(
                        f"{int(admin_global):010d}"
                        if admin_global is not None
                        else None
                    ),
                )
            )

        return AdminBonusActivity(
            summary=AdminBonusSummary(
                total_amount=str(summary_row["total_amount"]),
                tasks_amount=str(summary_row["tasks_amount"]),
                referrals_amount=str(summary_row["referrals_amount"]),
                manual_amount=str(summary_row["manual_amount"]),
                total_count=int(summary_row["total_count"] or 0),
                tasks_count=int(summary_row["tasks_count"] or 0),
                referrals_count=int(
                    summary_row["referrals_count"] or 0
                ),
                manual_count=int(summary_row["manual_count"] or 0),
                task_breakdown=[
                    AdminTaskBonusBreakdown(
                        kind=kind,
                        amount=str(
                            summary_row.get(f"{kind}_amount") or 0
                        ),
                        count=int(
                            summary_row.get(f"{kind}_count") or 0
                        ),
                    )
                    for kind in TASK_BONUS_KINDS
                ],
                unclassified_task_amount=str(
                    summary_row.get("unclassified_task_amount") or 0
                ),
                unclassified_task_count=int(
                    summary_row.get("unclassified_task_count") or 0
                ),
            ),
            items=items,
            limit=safe_limit,
            offset=safe_offset,
        )


__all__ = [
    "AdminBonusActivity",
    "AdminBonusItem",
    "AdminBonusSummary",
    "AdminBonusesService",
]
