"""Provider-bound encrypted credentials, always read live."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
import hashlib
import hmac
import json
import re

from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.core.logging_core import remember_runtime_secret
from app.crud import ton_provider_credentials_crud as crud
from app.domain.ton_provider_schedule import Provider
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.ext.asyncio import AsyncSession


class TonCredentialError(RuntimeError):
    """Constant error codes, without tokens or DB contents."""


@dataclass(frozen=True)
class TonCredential:
    api_key: str = field(repr=False)
    source: Literal["env", "override", "none"]
    updated_at: datetime | None = None


def _cipher() -> Fernet:
    settings = get_settings()
    root = settings.TON_PROVIDER_SECRETS_ENCRYPTION_KEY
    if not root:
        raise TonCredentialError("TON_CREDENTIAL_MASTER_UNAVAILABLE")
    if root in {
        settings.ADS_SECRETS_ENCRYPTION_KEY, settings.SECRET_KEY,
    }:
        raise TonCredentialError(
            "TON_CREDENTIAL_MASTER_NOT_INDEPENDENT"
        )
    try:
        return Fernet(root.encode("ascii"))
    except (ValueError, UnicodeError):
        raise TonCredentialError(
            "TON_CREDENTIAL_MASTER_INVALID"
        ) from None


def encryption_available() -> bool:
    try:
        _cipher()
        return True
    except TonCredentialError:
        return False


def validate_key(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"[!-~]{1,512}", value
    ):
        raise TonCredentialError("TON_CREDENTIAL_INPUT_INVALID")
    return value


def encrypt_key(provider: Provider, api_key: str) -> str:
    key = validate_key(api_key)
    return _cipher().encrypt(json.dumps(
        {"v": 1, "provider": provider, "api_key": key},
        separators=(",", ":"),
    ).encode("ascii")).decode("ascii")


def decrypt_key(provider: Provider, ciphertext: str) -> str:
    try:
        value = json.loads(_cipher().decrypt(
            ciphertext.encode("ascii")
        ).decode("ascii"))
        if (
            not isinstance(value, dict)
            or set(value) != {"v", "provider", "api_key"}
            or value["v"] != 1 or value["provider"] != provider
        ):
            raise ValueError
        return validate_key(value["api_key"])
    except (InvalidToken, ValueError, TypeError, UnicodeError):
        raise TonCredentialError(
            "TON_CREDENTIAL_DECRYPT_FAILED"
        ) from None


def env_key(provider: Provider) -> str:
    settings = get_settings()
    raw = (
        settings.TON_API_KEY if provider == "tonapi"
        else settings.TONCENTER_API_KEY
    )
    return str(raw or "").strip()


async def read_credential(
    db: AsyncSession, provider: Provider, *, present: bool,
) -> TonCredential:
    row = await crud.read_credential(db, provider) if present else None
    if row is not None:
        key = decrypt_key(provider, row[0])
        remember_runtime_secret(key)
        return TonCredential(key, "override", row[1])
    key = env_key(provider)
    if key:
        remember_runtime_secret(key)
    return TonCredential(key, "env" if key else "none")


async def resolve_ton_provider_key(provider: Provider) -> str:
    # Check the actual row even if the encryption master is absent:
    # losing the key must never silently revert a configured override.
    async with db_session() as db:
        present = await crud.storage_present(db)
        result = await read_credential(db, provider, present=present)
    return result.api_key


def credential_health_revision(
    provider: Provider, credential: TonCredential,
) -> str | None:
    if credential.source == "override" and credential.updated_at:
        return credential.updated_at.isoformat()
    if credential.source != "env":
        return None
    settings = get_settings()
    root = (settings.TON_PROVIDER_SECRETS_ENCRYPTION_KEY
            or settings.SECRET_KEY)
    if not root:
        return None
    # Only a purpose-separated keyed revision, never a key or raw hash.
    return hmac.new(
        root.encode(),
        f"ton-health:{provider}:{credential.api_key}".encode(),
        hashlib.sha256,
    ).hexdigest()
