(
    'Scoped, short-lived website redirect attempts; not proof of '
    'viewing content.'
)

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from app.core.errors_core import EFHCError, TasksError
from app.core.security_core import create_jwt_token, decode_jwt_token
from app.crud.auth_runtime_crud import read_active_shop_source
from app.identity.auth_context import AuthContext
from app.identity.auth_provider import AuthProvider
from app.identity.types import parse_global_id
from app.lib.time import utcnow
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

VISIT_AUDIENCE = "efhc_website_redirect"
VISIT_PROOF_PREFIX = "website_redirect:"
VISIT_TTL = timedelta(minutes=15)


def website_visit_target(kind: str, code: str, meta: Any) -> str | None:
    (
        'Only the configured website template or exact pre-template '
        'catalogue row.'
    )
    if kind != "visit" or not isinstance(meta, dict):
        return None
    template = meta.get("template")
    if template is None:
        if code != "demo_website_visit":
            return None
    elif (
        not isinstance(template, dict)
        or template.get("id") != "website_visit"
    ):
        return None
    automatic = meta.get("automatic")
    if (
        not isinstance(automatic, dict)
        or automatic.get("platform") != "web"
        or automatic.get("action") != "visit"
    ):
        return None
    raw = automatic.get("target_url")
    if (
        not isinstance(raw, str)
        or not raw
        or len(raw) > 1024
        or re.search(r"[\\\s\x00-\x1f\x7f]", raw)
    ):
        return None
    try:
        url = urlsplit(raw)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or url.password is not None
        ):
            return None
        _ = url.port
    except ValueError:
        return None
    return raw


class WebsiteVisitActivationError(EFHCError):
    def __init__(self) -> None:
        super().__init__(
            code="website_visit_activation",
            message="Website visit configuration invalid",
            http_status=409,
            details={"reason": "website_visit_target_invalid"},
        )


def website_visit_failure(
    reason: str = "website_visit_confirmation_required",
) -> TasksError:
    return TasksError(
        "Website redirect not confirmed", details={"reason": reason}
    )


def _target_fingerprint(target: str) -> str:
    return hashlib.sha256(target.encode("utf-8")).hexdigest()


def _reward_text(reward: Any) -> str:
    return format(Decimal(str(reward)), ".8f")


@dataclass(frozen=True, slots=True)
class WebsiteVisitAttempt:
    global_id: int
    session_id: uuid.UUID
    provider: AuthProvider
    task_id: int
    code: str
    target_hash: str
    reward: str
    nonce: str
    issued_at_us: int

    def newer_than(self, marker: str) -> bool:
        match = re.fullmatch(
            r"website_redirect:([0-9]+):[0-9a-f]{32}", marker
        )
        return match is not None and self.issued_at_us > int(match[1])

    @property
    def marker(self) -> str:
        return f"{VISIT_PROOF_PREFIX}{self.issued_at_us}:{self.nonce}"

    def matches(
        self, *, task_id: int, code: str, target: str, reward: Any
    ) -> bool:
        return (
            self.task_id == task_id
            and self.code == code
            and self.target_hash == _target_fingerprint(target)
            and self.reward == _reward_text(reward)
        )


def issue_website_visit_attempt(
    context: AuthContext | None,
    *,
    task_id: int,
    code: str,
    kind: str,
    meta: Any,
    limit_per_user: int,
    reward: Any,
) -> dict[str, str] | None:
    (
        'Stateless issuance in authenticated read; no submission, '
        'mutation or payment.'
    )
    if (
        not isinstance(context, AuthContext)
        or context.provider is AuthProvider.MOCK
        or not context.session_id
        or limit_per_user != 1
        or Decimal(str(reward)) <= 0
    ):
        return None
    target = website_visit_target(kind, code, meta)
    if target is None:
        return None
    try:
        source = uuid.UUID(context.session_id)
    except ValueError:
        return None
    issued_at = utcnow()
    expires_at = issued_at + VISIT_TTL
    token = create_jwt_token(
        "website_visit_redirect",
        expires_delta=VISIT_TTL,
        extra={
            "aud": VISIT_AUDIENCE,
            "kind": "website_visit_redirect",
            "global_id": f"{context.global_id.value:010d}",
            "session_id": str(source),
            "provider": context.provider.value,
            "task_id": int(task_id),
            "task_code": code,
            "target_hash": _target_fingerprint(target),
            "reward": _reward_text(reward),
            "issued_at_us": int(issued_at.timestamp() * 1_000_000),
        },
    )
    return {"ticket": token, "expires_at": expires_at.isoformat()}


def decode_website_visit_attempt(token: str) -> WebsiteVisitAttempt:
    (
        'Only our signed scoped ticket; never parse client-supplied '
        'redirect targets.'
    )
    if not isinstance(token, str) or not 1 <= len(token) <= 2048:
        raise website_visit_failure()
    try:
        claims = decode_jwt_token(
            token, expected_audience=VISIT_AUDIENCE
        )
        if (
            claims.get("sub") != "website_visit_redirect"
            or claims.get("kind") != "website_visit_redirect"
        ):
            raise ValueError
        if not isinstance(claims.get("exp"), int) or not isinstance(
            claims.get("iat"), int
        ):
            raise ValueError
        provider = AuthProvider.from_wire(claims["provider"])
        if provider is AuthProvider.MOCK:
            raise ValueError
        gid = parse_global_id(claims["global_id"]).value
        task_id = int(claims["task_id"])
        code = str(claims["task_code"])
        target_hash = str(claims["target_hash"])
        reward = str(claims["reward"])
        nonce = str(claims["jti"])
        issued_at_us = int(claims["issued_at_us"])
        if (
            task_id < 1
            or not code
            or len(code) > 64
            or issued_at_us < 1
            or abs(issued_at_us // 1_000_000 - claims["iat"]) > 1
            or re.fullmatch(r"[0-9a-f]{64}", target_hash) is None
            or re.fullmatch(r"[0-9a-f]{32}", nonce) is None
            or re.fullmatch(r"[0-9]+\.[0-9]{8}", reward) is None
        ):
            raise ValueError
        source = uuid.UUID(str(claims["session_id"]))
    except (
        HTTPException,
        KeyError,
        TypeError,
        ValueError,
        RuntimeError,
    ):
        raise website_visit_failure() from None
    return WebsiteVisitAttempt(
        gid,
        source,
        provider,
        task_id,
        code,
        target_hash,
        reward,
        nonce,
        issued_at_us,
    )


async def require_website_visit_source(
    db: AsyncSession, attempt: WebsiteVisitAttempt
) -> None:
    # Same canonical live-native-session predicate used by scoped Shop
    # transport.
    # No Shop token or Shop API permissions are involved.
    expiry = await read_active_shop_source(
        db,
        global_id=attempt.global_id,
        session_id=attempt.session_id,
        provider=attempt.provider.value,
        now=utcnow(),
    )
    if expiry is None:
        raise website_visit_failure()
