from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class TemplateOut(BaseModel):
    key: str
    content: str | None = None
    description: str
    updated_at: datetime


class TemplateUpdateIn(BaseModel):
    content: str | None = Field(default=None)
