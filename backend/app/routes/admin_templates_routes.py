from __future__ import annotations

from typing import Annotated

from app.deps import get_db, require_admin, require_admin_write
from app.schemas.admin.admin_templates_api_schemas import (
    TemplateOut,
    TemplateUpdateIn,
)
from app.services.admin.admin_templates_service import (
    get__all__templates,
    update_template,
)
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(
    prefix="/admin/templates",
    tags=["admin:templates"],
)






@router.get(
    "",
    response_model=list[TemplateOut],
    dependencies=[Depends(require_admin)],
)
async def list_templates_admin(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> list[TemplateOut]:
    rows = await get__all__templates(db)
    return [TemplateOut(**row) for row in rows]


@router.put(
    "/{key}",
    response_model=TemplateOut,
    dependencies=[Depends(require_admin_write)],
)
async def update_template_admin(
    key: str,
    payload: TemplateUpdateIn,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> TemplateOut:
    row = await update_template(
        db,
        key=str(key),
        content=payload.content,
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Шаблон не найден",
        )
    return TemplateOut(**row)
