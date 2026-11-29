"""Strict comparison evidence, not a new settlement identity or DTO."""
from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from typing import Any, Literal

from app.integrations.ton_sdk_pagination import unsigned_int
from app.lib.ton_address import canonicalize_ton_address


def hash_bytes(value: object) -> bytes:
    """Compare binary hash encodings without changing stored tx_hash."""
    if not isinstance(value, str):
        raise ValueError("missing transaction hash")
    if re.fullmatch(r"[0-9a-fA-F]{64}", value):
        return bytes.fromhex(value)
    if not re.fullmatch(r"(?:[A-Za-z0-9+/]{43}|[A-Za-z0-9_-]{43})=?", value):
        raise ValueError("invalid transaction hash")
    try:
        result = base64.b64decode(
            value.rstrip("=") + "=", altchars=b"-_", validate=True,
        )
    except (ValueError, binascii.Error) as exc:
        raise ValueError("invalid transaction hash") from exc
    if len(result) != 32:
        raise ValueError("invalid transaction hash length")
    if base64.urlsafe_b64encode(result).decode().rstrip("=") != (
        value.rstrip("=").replace("+", "-").replace("/", "_")
    ):
        raise ValueError("noncanonical transaction hash encoding")
    return result


def _address(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("address")
    if not isinstance(value, str):
        raise ValueError("missing address")
    return canonicalize_ton_address(value)


@dataclass(frozen=True, slots=True)
class TransferObservation:
    provider: Literal["tonapi", "toncenter"]
    source_hash: str
    hash_binary: bytes
    source: str
    destination: str
    master: str
    atomic: int
    utime: int
    lt: int


def jetton_observation(
    provider: Literal["tonapi", "toncenter"], row: dict[str, Any],
) -> TransferObservation:
    """Strictly normalize identity fields for read-only equivalence tests.

    This does not establish trace success, wallet ownership, memo, finality
    or historical settlement identity. Never pass it to financial services.
    """
    if provider == "tonapi":
        jetton = row.get("jetton")
        if not isinstance(jetton, dict):
            raise ValueError("missing jetton master")
        master = jetton.get("address")
        lt, utime = row.get("lt"), row.get("utime")
    elif provider == "toncenter":
        master = row.get("jetton_master")
        lt, utime = row.get("transaction_lt"), row.get("transaction_now")
    else:
        raise ValueError("unsupported provider")
    raw_hash = row.get("transaction_hash")
    identity = hash_bytes(raw_hash)
    amount, timestamp = unsigned_int(row.get("amount")), unsigned_int(utime)
    if amount == 0 or timestamp == 0:
        raise ValueError("invalid transfer amount or time")
    return TransferObservation(
        provider=provider, source_hash=raw_hash, hash_binary=identity,
        source=_address(row.get("source")),
        destination=_address(row.get("destination")), master=_address(master),
        atomic=amount, utime=timestamp, lt=unsigned_int(lt),
    )


@dataclass(frozen=True, slots=True)
class NativeObservation:
    provider: Literal["tonapi", "toncenter"]
    source_hash: str
    hash_binary: bytes
    message_hash: bytes
    source: str
    destination: str
    atomic: int
    utime: int
    lt: int


def native_observation(
    provider: Literal["tonapi", "toncenter"], row: dict[str, Any],
    *, expected_account: str,
) -> NativeObservation:
    """Extract exact inbound native message evidence for comparison only.

    A non-aborted transaction is not a proof of finality or of an independent
    native payment (e.g. Jetton forwarding gas). Do not settle from this DTO.
    """
    message = row.get("in_msg")
    if not isinstance(message, dict):
        raise ValueError("missing inbound message")
    if provider == "tonapi":
        if (
            row.get("success") is not True or row.get("aborted") is not False
            or message.get("msg_type") != "int_msg"
        ):
            raise ValueError("unqualified TonAPI transaction")
        timestamp = unsigned_int(row.get("utime"))
    elif provider == "toncenter":
        description = row.get("description")
        if (
            not isinstance(description, dict)
            or description.get("aborted") is not False
            or row.get("emulated") is True
        ):
            raise ValueError("unqualified TON Center transaction")
        timestamp = unsigned_int(row.get("now"))
    else:
        raise ValueError("unsupported provider")
    if message.get("bounced") is not False:
        raise ValueError("bounced or unknown inbound message")
    expected = _address(expected_account)
    destination = _address(message.get("destination"))
    if destination != expected or _address(row.get("account")) != expected:
        raise ValueError("unexpected receiving account")
    amount, lt = unsigned_int(message.get("value")), unsigned_int(row.get("lt"))
    if amount == 0 or timestamp == 0 or lt == 0:
        raise ValueError("invalid native amount, time or LT")
    raw_hash = row.get("hash")
    return NativeObservation(
        provider=provider, source_hash=raw_hash, hash_binary=hash_bytes(raw_hash),
        message_hash=hash_bytes(message.get("hash")),
        source=_address(message.get("source")), destination=destination,
        atomic=amount, utime=timestamp, lt=lt,
    )


def same_native_observation(left: NativeObservation, right: NativeObservation) -> bool:
    """Compare independent provider observations, never rewrite a stored hash."""
    return left.provider != right.provider and (
        left.hash_binary, left.message_hash, left.source, left.destination,
        left.atomic, left.utime, left.lt,
    ) == (
        right.hash_binary, right.message_hash, right.source, right.destination,
        right.atomic, right.utime, right.lt,
    )
