"""Server-owned notification preferences; no financial mutation."""

from __future__ import annotations

from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    model_validator,
)

NotificationLanguage = Literal[
    "ru",
    "en",
    "uk",
    "de",
    "fr",
    "es",
    "it",
    "tr",
    "pl",
    "da",
    "hi",
    "id",
    "sw",
    "pt",
    "ko",
    "ja",
    "fil",
    "ms",
    "th",
    "vi",
    "nl",
    "pt-BR",
]


class NotificationPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    language: NotificationLanguage | None = None
    revision: int = Field(default=0, ge=0, le=9007199254740991)


class NotificationPreferenceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(
        ge=0, le=9007199254740990, strict=True
    )
    enabled: StrictBool | None = None
    language: NotificationLanguage | None = None

    @model_validator(mode="after")
    def explicit_fields(self) -> NotificationPreferenceUpdate:
        fields = self.model_fields_set & {"enabled", "language"}
        if not fields or any(
            getattr(self, key) is None for key in fields
        ):
            raise ValueError("Explicit notification settings required")
        return self
