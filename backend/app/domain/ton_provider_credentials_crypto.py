"""Pure provider-bound credential envelope verification."""

from __future__ import annotations

import json
import re

from cryptography.fernet import Fernet, InvalidToken

from app.domain.ton_provider_schedule import Provider


class TonCredentialError(RuntimeError):
    """Constant error codes, without tokens or DB contents."""


def validate_key(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"[!-~]{1,512}", value
    ):
        raise TonCredentialError("TON_CREDENTIAL_INPUT_INVALID")
    return value


def decrypt_with_cipher(
    provider: Provider, ciphertext: str, cipher: Fernet,
) -> str:
    try:
        value = json.loads(cipher.decrypt(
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


