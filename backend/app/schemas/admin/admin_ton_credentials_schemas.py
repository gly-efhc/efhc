"""Status-only admin DTO. Credentials are never response fields."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


CredentialStatus = Literal[
    "working", "not_configured", "unchecked", "access_error",
    "rate_limit", "timeout", "network_error", "invalid_response",
    "unavailable",
]


class ProviderCredentialOut(BaseModel):
    source: Literal["env", "override", "none", "unavailable"]
    configured: bool | None
    connected: bool | None
    status: CredentialStatus = "unchecked"
    checked_at: datetime | None = None
    updated_at: datetime | None


class TonCredentialsOut(BaseModel):
    editable: bool
    tonapi: ProviderCredentialOut
    toncenter: ProviderCredentialOut
