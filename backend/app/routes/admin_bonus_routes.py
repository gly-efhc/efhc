(
    'Admin API раздела «Бонусы и начисления».\n'
    '\n'
    'Раздел только читает активные журналы бонусов. Ручное начисление '
    'выполняется\n'
    'через единый денежный маршрут ``POST /admin/transfer`` и не '
    'дублируется здесь.\n'
)

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from app.deps import get_db, require_admin
from app.identity.api_contract import ApiExternalGlobalId
from app.services.admin.admin_bonus_service import (
    AdminBonusActivity,
    AdminBonusesService,
)
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(prefix="/admin/bonuses", tags=["admin:bonuses"])


@router.get("", response_model=AdminBonusActivity)
async def admin_bonus_activity(
    source: Annotated[str, Query(max_length=32)] = "all",
    global_id: Annotated[ApiExternalGlobalId | None, Query()] = None,
    date_from: Annotated[datetime | None, Query()] = None,
    date_to: Annotated[datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    summary_only: Annotated[bool, Query()] = False,
    *,
    _auth: Annotated[Any, Depends(require_admin)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> AdminBonusActivity:
    (
        'Показать реальные бонусы из заданий, рефералов и ручных '
        'начислений.'
    )

    try:
        return await AdminBonusesService.list_activity(
            db,
            source=source,
            global_id=(
                int(global_id) if global_id is not None else None
            ),
            date_from=date_from,
            date_to=date_to,
            limit=limit,
            offset=offset,
            summary_only=summary_only,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


__all__ = ["router"]
