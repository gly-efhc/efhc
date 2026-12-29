from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class ProfilePhotoSourceResponse(BaseModel):
    (
        'Безопасное описание provider photo без provider subject и '
        'credentials.'
    )

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str
    avatar_url: str
    is_primary: bool = False


class ProfilePhotoSourcesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    items: tuple[ProfilePhotoSourceResponse, ...] = ()
