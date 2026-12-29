(
    'Owner-scoped opaque launch attempts and Ed25519 partner '
    'confirmation.\n'
    '\n'
    'The partner authenticates an event, not a balance or a user ID. '
    'The task\n'
    'submission is the sole owner/attempt record; no new credential '
    'table is needed.\n'
)

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from app.core.errors_core import EFHCError, TasksError
from app.lib.time import utcnow
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PublicKey,
)

PARTNER_KINDS = frozenset({"partner_webapp", "partner_bot"})
PARTNER_PROOF_PREFIX = "partner_attempt:"
PARTNER_TTL = timedelta(minutes=15)
_PARTNER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_ATTEMPT = re.compile(r"a([1-9][0-9]{0,18})_([A-Za-z0-9_-]{43})")


class PartnerTaskActivationError(EFHCError):
    def __init__(self) -> None:
        super().__init__(
            code="partner_task_activation",
            message="Partner signing configuration invalid",
            http_status=409,
            details={"reason": "partner_proof_config_invalid"},
        )


def partner_failure(
    reason: str = "partner_confirmation_required",
) -> TasksError:
    return TasksError(
        "Partner confirmation unavailable", details={"reason": reason}
    )


@dataclass(frozen=True, slots=True)
class PartnerTaskConfig:
    partner_id: str
    event: str
    public_key: str
    target: str
    parameter: str

    def fingerprint(
        self, *, task_id: int, code: str, kind: str, reward: Any
    ) -> str:
        values = [
            task_id,
            code,
            kind,
            self.partner_id,
            self.event,
            self.public_key,
            self.target,
            self.parameter,
            format(Decimal(str(reward)), ".8f"),
        ]
        return hashlib.sha256(
            json.dumps(values, separators=(",", ":")).encode()
        ).hexdigest()

    def launch(self, attempt: str) -> str:
        url = urlsplit(self.target)
        extra = urlencode({self.parameter: attempt})
        query = f"{url.query}&{extra}" if url.query else extra
        return urlunsplit(
            (url.scheme, url.netloc, url.path, query, url.fragment)
        )


def partner_task_config(
    kind: str, meta: Any
) -> PartnerTaskConfig | None:
    if kind not in PARTNER_KINDS or not isinstance(meta, dict):
        return None
    template = meta.get("template")
    automatic = meta.get("automatic")
    proof = meta.get("partner_proof")
    event = "start_bot" if kind == "partner_bot" else "open_webapp"
    platform = "telegram" if kind == "partner_bot" else "web"
    if (
        not isinstance(template, dict)
        or template.get("id") != kind
        or not isinstance(automatic, dict)
        or automatic.get("action") != event
        or automatic.get("platform") != platform
        or not isinstance(proof, dict)
    ):
        return None
    partner_id, key = (
        proof.get("partner_id"),
        proof.get("ed25519_public_key"),
    )
    target = automatic.get("target_url")
    if (
        not isinstance(partner_id, str)
        or _PARTNER_ID.fullmatch(partner_id) is None
        or not isinstance(key, str)
        or re.fullmatch(r"[0-9a-f]{64}", key) is None
        or not isinstance(target, str)
        or not target
        or len(target) > 768
        or re.search(r"[\\\s\x00-\x1f\x7f]", target)
    ):
        return None
    try:
        url = urlsplit(target)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
        ):
            return None
        _ = url.port
        telegram = (
            url.hostname in {"t.me", "www.t.me"} and url.port is None
        )
        if kind == "partner_bot":
            if not telegram or not re.fullmatch(
                r"/[A-Za-z0-9_]{4,}bot/?", url.path, re.IGNORECASE
            ):
                return None
            parameter = "start"
        elif telegram:
            if not re.fullmatch(
                r"/[A-Za-z0-9_]{4,}(?:/[A-Za-z0-9_]+)?/?", url.path
            ):
                return None
            parameter = "startapp"
        else:
            parameter = "efhc_attempt"
        if any(
            name.lower() == parameter
            for name, _ in parse_qsl(url.query, keep_blank_values=True)
        ):
            return None
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key))
    except (ValueError, OverflowError):
        return None
    return PartnerTaskConfig(partner_id, event, key, target, parameter)


def attempt_submission_id(token: str) -> int:
    match = _ATTEMPT.fullmatch(token)
    if match is None or int(match[1]) > 9_223_372_036_854_775_807:
        raise partner_failure()
    return int(match[1])


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class PartnerAttempt:
    digest: str
    issued_at: int
    expires_at: int
    config_hash: str
    subject_digest: str
    verified_signature_hash: str | None = None

    def marker(self) -> str:
        return PARTNER_PROOF_PREFIX + json.dumps(
            {
                "digest": self.digest,
                "issued_at": self.issued_at,
                "expires_at": self.expires_at,
                "config_hash": self.config_hash,
                "subject_digest": self.subject_digest,
                "verified_signature_hash": self.verified_signature_hash,
            },
            separators=(",", ":"),
        )

    def validate(
        self,
        token: str,
        *,
        timestamp: int,
        config_hash: str,
        telegram_subject: str,
    ) -> None:
        now = int(utcnow().timestamp())
        if (
            not hmac.compare_digest(self.digest, _digest(token))
            or not hmac.compare_digest(self.config_hash, config_hash)
            or not hmac.compare_digest(
                self.subject_digest,
                _subject_digest(telegram_subject),
            )
            or not self.issued_at <= timestamp <= self.expires_at
            or timestamp > now + 60
            or now > self.expires_at
        ):
            raise partner_failure()


def _subject_digest(subject: str) -> str:
    if (
        re.fullmatch(r"[1-9][0-9]{0,18}", subject) is None
        or int(subject) > 9_223_372_036_854_775_807
    ):
        raise partner_failure()
    return hashlib.sha256(
        ("telegram:" + subject).encode("ascii")
    ).hexdigest()


def new_partner_attempt(
    submission_id: int,
    config_hash: str,
    telegram_subject: str,
) -> tuple[str, PartnerAttempt]:
    token = f"a{submission_id}_{secrets.token_urlsafe(32)}"
    now = utcnow()
    return token, PartnerAttempt(
        _digest(token),
        int(now.timestamp()),
        int((now + PARTNER_TTL).timestamp()),
        config_hash,
        _subject_digest(telegram_subject),
    )


def read_partner_attempt(marker: str | None) -> PartnerAttempt:
    if not isinstance(marker, str) or not marker.startswith(
        PARTNER_PROOF_PREFIX
    ):
        raise partner_failure()
    try:
        values = json.loads(marker[len(PARTNER_PROOF_PREFIX) :])
        return PartnerAttempt(**values)
    except (TypeError, ValueError):
        raise partner_failure() from None


def partner_signature_message(
    token: str,
    partner_id: str,
    event: str,
    timestamp: int,
    telegram_subject: str,
) -> bytes:
    return (
        f"EFHC-PARTNER-CALLBACK\n{token}\n{partner_id}\n{event}\n"
        f"{timestamp}\n{telegram_subject}"
    ).encode("ascii")


def verify_partner_signature(
    config: PartnerTaskConfig,
    *,
    token: str,
    partner_id: str,
    event: str,
    timestamp: int,
    telegram_subject: str,
    signature: str,
) -> str:
    if (
        partner_id != config.partner_id
        or event != config.event
        or re.fullmatch(r"[0-9a-f]{128}", signature) is None
    ):
        raise partner_failure()
    try:
        Ed25519PublicKey.from_public_bytes(
            bytes.fromhex(config.public_key)
        ).verify(
            bytes.fromhex(signature),
            partner_signature_message(
                token,
                partner_id,
                event,
                timestamp,
                telegram_subject,
            ),
        )
    except (InvalidSignature, ValueError, UnicodeError):
        raise partner_failure() from None
    return hashlib.sha256(bytes.fromhex(signature)).hexdigest()
