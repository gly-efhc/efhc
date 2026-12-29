from __future__ import annotations

from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

AvatarIcon = Literal["EI-07"]


def validate_https_avatar_url(value: str) -> str:
    """Validate lexically; never make a backend GET/HEAD to user URL."""
    if not isinstance(value, str):
        raise ValueError("invalid_avatar_url")
    value = value.strip()
    if (
        not value
        or len(value) > 2048
        or "\\" in value
        or any(
            ch.isspace() or ord(ch) < 32 or ord(ch) == 127
            for ch in value
        )
    ):
        raise ValueError("invalid_avatar_url")
    try:
        parsed = urlsplit(value)
        _ = parsed.port
        if (
            parsed.scheme.lower() != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or "@" in parsed.netloc
        ):
            raise ValueError("invalid_avatar_url")
    except ValueError as exc:
        raise ValueError("invalid_avatar_url") from exc
    return value


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class AvatarCrop(StrictModel):
    x: int = Field(ge=0, le=100)
    y: int = Field(ge=0, le=100)
    zoom: int = Field(ge=100, le=300)


class ProviderChoice(StrictModel):
    kind: Literal["provider"]
    identityId: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    crop: AvatarCrop | None = None

    @field_validator("identityId")
    @classmethod
    def check_identity_id(cls, value: str) -> str:
        if int(value) > 9223372036854775807:
            raise ValueError("invalid_identity_id")
        return value


class UrlChoice(StrictModel):
    kind: Literal["url"]
    url: str = Field(max_length=2048)
    crop: AvatarCrop | None = None

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        return validate_https_avatar_url(value)


class IconChoice(StrictModel):
    kind: Literal["icon"]


class SystemChoice(StrictModel):
    kind: Literal["system"]
    systemId: str = Field(pattern=r"^avatar-(0[1-9]|10)$")


Selection = Annotated[
    ProviderChoice | UrlChoice | IconChoice | SystemChoice,
    Field(discriminator="kind"),
]


class AvatarPreference(StrictModel):
    schemaVersion: Literal[1]
    selection: Selection
    fallbackIcon: AvatarIcon


class AvatarUpdate(StrictModel):
    preference: AvatarPreference
    expectedRevision: int = Field(ge=0)


class AvatarEnvelope(StrictModel):
    preference: AvatarPreference
    revision: int
    updatedAt: str | None
    savedUrl: UrlChoice | None = None


class AvatarSource(StrictModel):
    identityId: str
    provider: str
    label: str
    avatarUrl: str | None
    status: Literal[
        "available", "no_photo", "unsupported", "reauth_required"
    ]
    photoRevision: str


class AvatarSources(StrictModel):
    items: list[AvatarSource]


class ProfileUsernameUpdate(StrictModel):
    # Backward-compatible display field; this never changes Telegram
    # username.
    username: str | None = Field(
        default=None, min_length=1, max_length=64
    )
    first_name: str | None = Field(
        default=None, min_length=1, max_length=64
    )
    last_name: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def one_name_input(self) -> ProfileUsernameUpdate:
        if self.username is None and self.first_name is None:
            raise ValueError("profile_name_required")
        if self.username is not None and (
            self.first_name is not None or self.last_name is not None
        ):
            raise ValueError("profile_name_input_conflict")
        return self


class ProfileUsernameOut(StrictModel):
    global_id: str = Field(pattern=r"^[0-9]{10}$")
    username: str | None
    first_name: str | None = None
    last_name: str | None = None
    telegram_username: str | None = None
