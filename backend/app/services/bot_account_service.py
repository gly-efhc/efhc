"""Bot account and receipt use cases; authoritative webhook owns root transaction."""
from __future__ import annotations

from datetime import datetime
from app.crud import user_crud, telegram_update_crud
from app.models.user_models import User
from sqlalchemy.ext.asyncio import AsyncSession


async def get_user_by_telegram_subject(db: AsyncSession, *, tg_id: int) -> User | None:
    return await user_crud.get_user_by_telegram_subject(db, tg_id=tg_id)


async def record_update_receipt(db: AsyncSession, *, update_id: int, received_at: datetime) -> None:
    # Optional legacy receipt table must not abort the authoritative webhook transaction.
    # Duplicate authorization is still handled by process_verified_update.
    async with db.begin_nested():
        await telegram_update_crud.insert_update_receipt(db, update_id=update_id, received_at=received_at)
