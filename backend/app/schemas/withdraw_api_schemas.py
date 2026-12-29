from __future__ import annotations

from app.schemas.id_schemas import ApiLifetimeId
from pydantic import BaseModel, Field


class WithdrawCreateIn(BaseModel):
    amount: str = Field(
        ...,
        description="Сумма EFHCm к выводу (d8 строкой)",
    )
    wallet_id: ApiLifetimeId = Field(
        ...,
        gt=0,
        description=(
            'ID выбранной verified active wallet binding текущего '
            'global_id'
        ),
    )


class WithdrawOut(BaseModel):
    id: ApiLifetimeId
    global_id: str
    amount: str
    status: str
    created_at: str
    updated_at: str
    cancel_requested: bool = False


class WithdrawDetailOut(WithdrawOut):
    idempotency_key: str
    hold_done: bool
    refund_done: bool
    payout_ref: str | None = None


class WithdrawPageOut(BaseModel):
    items: list[WithdrawOut]
    next_cursor: str | None
