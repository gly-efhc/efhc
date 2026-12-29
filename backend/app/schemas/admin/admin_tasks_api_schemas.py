from datetime import datetime
from decimal import Decimal
from typing import Any

from app.deps import d8
from app.identity.api_contract import ApiExternalGlobalId
from app.schemas.id_schemas import ApiLifetimeId
from pydantic import BaseModel, Field, field_validator


class TaskCreate(BaseModel):
    """Полная модель создания задания из Admin Tasks Editor."""

    code: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=255)
    description: str | None = None
    is_active: bool = True
    bonus_efhc: str = Field(
        ...,
        description="Бонус EFHC в формате Decimal(18,8).",
    )
    kind: str = Field("custom", min_length=1, max_length=50)
    price_usd_hint: str | None = None
    limit_per_user: int = Field(1, ge=0)
    total_limit: int | None = Field(None, ge=0)
    proof_type: str | None = Field(None, max_length=50)
    proof_hint: str | None = Field(None, max_length=255)
    meta: dict[str, Any] | None = None

    @field_validator("code", "title", "kind")
    def _v_required_text(cls, v: str) -> str:
        """Убирать пробелы и запрещать пустые обязательные поля."""
        value = str(v).strip()
        if not value:
            raise ValueError("поле не может быть пустым")
        return value

    @field_validator("bonus_efhc")
    def _v_bonus(cls, v: str) -> str:
        """Валидировать положительный бонус и нормализовать к d8."""
        amt = d8(v)
        if amt <= Decimal("0"):
            raise ValueError("поле бонуса должно быть > 0")
        return str(amt)

    @field_validator("price_usd_hint")
    def _v_price(cls, v: str | None) -> str | None:
        """Валидировать необязательную подсказку стоимости в USD."""
        if v in (None, ""):
            return None
        amt = d8(v)
        if amt < Decimal("0"):
            raise ValueError("price_usd_hint должен быть >= 0")
        return str(amt)


class TaskUpdate(BaseModel):
    """Частичное редактирование canonical-модели задания."""

    code: str | None = Field(None, min_length=1, max_length=64)
    title: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    is_active: bool | None = None
    bonus_efhc: str | None = None
    kind: str | None = Field(None, min_length=1, max_length=50)
    price_usd_hint: str | None = None
    limit_per_user: int | None = Field(None, ge=0)
    total_limit: int | None = Field(None, ge=0)
    proof_type: str | None = Field(None, max_length=50)
    proof_hint: str | None = Field(None, max_length=255)
    meta: dict[str, Any] | None = None

    @field_validator("code", "title", "kind")
    def _v_optional_text(cls, v: str | None) -> str | None:
        """Нормализовать редактируемые строковые поля."""
        if v is None:
            return None
        value = str(v).strip()
        if not value:
            raise ValueError("поле не может быть пустым")
        return value

    @field_validator("bonus_efhc")
    def _v_bonus(cls, v: str | None) -> str | None:
        """Валидировать положительный бонус и нормализовать к d8."""
        if v is None:
            return v
        amt = d8(v)
        if amt <= Decimal("0"):
            raise ValueError("поле бонуса должно быть > 0")
        return str(amt)

    @field_validator("price_usd_hint")
    def _v_price(cls, v: str | None) -> str | None:
        """Валидировать необязательную подсказку стоимости в USD."""
        if v in (None, ""):
            return None
        amt = d8(v)
        if amt < Decimal("0"):
            raise ValueError("price_usd_hint должен быть >= 0")
        return str(amt)


class TaskOut(BaseModel):
    """Полный DTO задания для многофункционального Admin Editor."""

    id: ApiLifetimeId
    code: str
    title: str
    description: str | None = None
    is_active: bool
    bonus_efhc: str
    kind: str
    price_usd_hint: str | None = None
    limit_per_user: int
    total_limit: int | None = None
    performed_count: int
    proof_type: str | None = None
    proof_hint: str | None = None
    meta: dict[str, Any] | None = None
    created_at: datetime
    updated_at: datetime


class PaginatedTasks(BaseModel):
    """Ответ со списком заданий (курсоры)."""

    items: list[TaskOut]
    next_cursor: str | None = None


class SubmissionOut(BaseModel):
    """DTO пользовательской заявки на задание."""

    id: ApiLifetimeId
    task_id: ApiLifetimeId
    global_id: ApiExternalGlobalId
    status: str
    proof_text: str | None = None
    proof_url: str | None = None
    submitted_at: datetime
    reviewed_at: datetime | None = None
    bonus_efhc: str | None = None
    moderator_global_id: ApiExternalGlobalId | None = None
    moderator_note: str | None = None


class PaginatedSubmissions(BaseModel):
    """Ответ со списком заявок (курсоры)."""

    items: list[SubmissionOut]
    next_cursor: str | None = None


class SubmissionModerateIn(BaseModel):
    """Вход модерации: approve/reject (+опциональная ручная сумма)."""

    approve: bool
    moderator_note: str | None = Field(
        None,
        description="Комментарий модератора для аудита и уведомления.",
    )
    bonus_override_efhc: str | None = Field(
        None,
        description=(
            "Необязательная ручная сумма бонуса (строка Decimal(30,8))"
        ),
    )

    @field_validator("bonus_override_efhc")
    def _v_override(cls, v: str | None) -> str | None:
        """Валидирует bonus_override_efhc и нормализует к d8."""
        if v is None:
            return v
        amt = d8(v)
        if amt <= Decimal("0"):
            raise ValueError(
                "bonus_override_efhc должен быть > 0 (сумма бонуса)"
            )
        return str(amt)


class TasksRefreshOut(BaseModel):
    ok: bool
    detail: str
    deleted: int = 0
    retention_days: int | None = None


# ----------------------------------------------------------------------
# CRUD заданий (без прямых денежных действий)
# ----------------------------------------------------------------------
