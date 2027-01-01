(
    'Browser Shop capability: one-time HUB exchange, not a native '
    'login.'
)

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from app.core.config_core import get_settings
from app.core.database_core import get_session_factory, new_session
from app.core.security_core import create_jwt_token, decode_jwt_token
from app.crud.auth_runtime_crud import read_active_shop_source
from app.identity.auth_context import AuthContext
from app.identity.auth_errors import (
    AuthChallengeNotConsumable,
    AuthChallengeRateLimited,
    InvalidAuthRuntimeInput,
)
from app.identity.auth_provider import AuthProvider
from app.identity.auth_runtime_services import AuthChallengeService
from app.identity.types import parse_global_id
from app.lib.time import utcnow
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

SHOP_HANDOFF_AUDIENCE = "efhc_buy_site"
SHOP_SESSION_AUDIENCE = "efhc_shopfront"
SHOP_HANDOFF_PURPOSE = "shop_handoff_exchange"


class ShopSessionError(Exception):
    def __init__(
        self,
        status_code: int = 401,
        detail: str = "SHOP_SESSION_INVALID",
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _denied() -> ShopSessionError:
    return ShopSessionError()


def _decode(token: str, audience: str) -> dict:
    try:
        return decode_jwt_token(token, expected_audience=audience)
    except HTTPException as exc:
        raise _denied() from exc


def _origin(value: str) -> str:
    """Normalize configured origins, never trust a Host header."""
    try:
        p = urlsplit(value)
        if not p.hostname or p.username or p.password:
            return ""
        protocol = p.scheme.lower()
        if protocol != "https":
            settings = get_settings()
            if (
                protocol != "http"
                or settings.env_normalized not in {"local", "ci"}
                or p.hostname not in {"localhost", "127.0.0.1", "::1"}
            ):
                return ""
        host = p.hostname.lower()
        if ":" in host:
            host = f"[{host}]"
        port = p.port
        if port is not None and port != (
            443 if protocol == "https" else 80
        ):
            host = f"{host}:{port}"
        return f"{protocol}://{host}"
    except (TypeError, ValueError):
        return ""


def _canonical_shop_url(configured: str) -> str:
    origin = _origin(configured)
    if not origin:
        return ""
    parsed = urlsplit(configured)
    if parsed.fragment or parsed.query:
        return ""
    base_path = parsed.path.rstrip("/")
    # Respect the trusted deployment prefix; only normalize the old Shop
    # route.
    for suffix in ("/browser-shop", "/shop"):
        if base_path.endswith(suffix):
            base_path = base_path[: -len(suffix)]
            break
    return origin + base_path + "/shop/"


def trusted_shop_url() -> str:
    settings = get_settings()
    explicit = str(
        getattr(settings, "HUB_EFHC_BUY_URL", "") or ""
    ).strip()
    if explicit:
        return _canonical_shop_url(explicit)
    for key in ("FRONTEND_URL", "APP_URL"):
        configured = str(getattr(settings, key, "") or "").strip()
        canonical = _canonical_shop_url(configured)
        if canonical:
            return canonical
    return ""


def _scope_origin(
    claims: dict, supplied: str | None, *, require_origin: bool
) -> None:
    expected = str(claims.get("shop_origin") or "")
    configured = _origin(trusted_shop_url())
    if not expected or expected != configured:
        raise _denied()
    # Same-origin GET need not carry Origin. Every browser write must
    # carry
    # the exact configured Shop origin; a non-origin string is never
    # accepted.
    if supplied:
        if supplied != expected:
            raise _denied()
    elif require_origin:
        raise _denied()


def is_shop_session_claims(claims: dict) -> bool:
    return (
        claims.get("kind") == "shop_session"
        and claims.get("aud") == SHOP_SESSION_AUDIENCE
    )


def _source_claims(claims: dict) -> tuple[int, uuid.UUID, AuthProvider]:
    try:
        owner = parse_global_id(claims["global_id"])
        source = uuid.UUID(str(claims["source_session_id"]))
        provider = AuthProvider.from_wire(claims["source_provider"])
        if provider is AuthProvider.MOCK:
            raise ValueError("mock source")
        return owner.value, source, provider
    except (KeyError, TypeError, ValueError, RuntimeError) as exc:
        raise _denied() from exc


async def require_active_shop_source(
    db: AsyncSession, claims: dict
) -> datetime:
    global_id, source, provider = _source_claims(claims)
    expiry = await read_active_shop_source(
        db,
        global_id=global_id,
        session_id=source,
        provider=provider.value,
        now=utcnow(),
    )
    if expiry is None:
        raise _denied()
    return expiry


def decode_handoff_exchange(token: str, origin: str | None) -> dict:
    claims = _decode(token, SHOP_HANDOFF_AUDIENCE)
    if (
        claims.get("kind") != "hub_efhc_handoff"
        or claims.get("aud") != SHOP_HANDOFF_AUDIENCE
    ):
        raise _denied()
    if not claims.get("exchange_challenge") or not claims.get(
        "exchange_challenge_id"
    ):
        raise _denied()
    _scope_origin(claims, origin, require_origin=True)
    _source_claims(claims)
    return claims


def decode_shop_credential(
    token: str,
    *,
    origin: str | None = None,
    allow_scope: bool = False,
    require_origin: bool = False,
) -> dict:
    if allow_scope:
        try:
            claims = _decode(token, SHOP_SESSION_AUDIENCE)
        except ShopSessionError:
            pass
        else:
            if not is_shop_session_claims(claims):
                raise _denied()
            _scope_origin(claims, origin, require_origin=require_origin)
            _source_claims(claims)
            return claims
    # Old already issued signed keys retain their original, short
    # lifetime.
    # A newly issued scoped exchange grant cannot directly execute
    # operations.
    claims = _decode(token, SHOP_HANDOFF_AUDIENCE)
    if (
        claims.get("kind") != "hub_efhc_handoff"
        or claims.get("aud") != SHOP_HANDOFF_AUDIENCE
    ):
        raise _denied()
    if claims.get("exchange_challenge") or claims.get(
        "exchange_challenge_id"
    ):
        raise _denied()
    return claims


async def issue_shop_handoff(
    context: AuthContext,
    *,
    owner: str,
    destination: str,
    ttl: timedelta,
) -> str:
    if (
        not isinstance(context, AuthContext)
        or context.provider is AuthProvider.MOCK
        or not context.session_id
    ):
        raise ShopSessionError(
            403, "SHOP_VERIFIED_NATIVE_SESSION_REQUIRED"
        )
    if str(context.global_id) != owner:
        raise _denied()
    origin = _origin(destination)
    if not origin:
        raise _denied()
    source = {
        "global_id": owner,
        "source_session_id": context.session_id,
        "source_provider": context.provider.value,
        "shop_origin": origin,
    }
    async with new_session() as db:
        await require_active_shop_source(db, source)
    # Existing challenge table stores only the opaque challenge hash.
    # Reuse
    # its bounded cleanup and single-consume transaction; no new auth
    # tables.
    fingerprint = hashlib.sha256(
        ("shop:" + context.session_id).encode()
    ).hexdigest()
    challenges = AuthChallengeService(
        get_session_factory(), issuance_fingerprint=fingerprint
    )
    try:
        challenge = await challenges.issue(
            provider=context.provider,
            purpose=SHOP_HANDOFF_PURPOSE,
            domain=origin,
            ttl=ttl,
        )
    except AuthChallengeRateLimited as exc:
        raise ShopSessionError(
            429, "SHOP_HANDOFF_RATE_LIMITED"
        ) from exc
    return create_jwt_token(
        "hub_efhc_handoff",
        expires_delta=ttl,
        extra={
            "kind": "hub_efhc_handoff",
            "aud": SHOP_HANDOFF_AUDIENCE,
            **source,
            "exchange_challenge": challenge.token,
            "exchange_challenge_id": str(challenge.challenge_id),
        },
    )


async def exchange_shop_handoff(token: str, origin: str | None) -> dict:
    claims = decode_handoff_exchange(token, origin)
    _owner, source, provider = _source_claims(claims)
    async with new_session() as db:
        source_expiry = await require_active_shop_source(db, claims)
    challenges = AuthChallengeService(get_session_factory())
    try:
        await challenges.consume(
            claims["exchange_challenge"],
            provider=provider,
            purpose=SHOP_HANDOFF_PURPOSE,
            domain=str(claims["shop_origin"]),
            expected_challenge_id=uuid.UUID(
                str(claims["exchange_challenge_id"])
            ),
        )
    except (
        ValueError,
        AuthChallengeNotConsumable,
        InvalidAuthRuntimeInput,
    ) as exc:
        raise _denied() from exc
    now = utcnow()
    ttl = min(timedelta(minutes=15), source_expiry - now)
    if ttl <= timedelta(0):
        raise _denied()
    scoped = create_jwt_token(
        "shop_session",
        expires_delta=ttl,
        extra={
            "kind": "shop_session",
            "aud": SHOP_SESSION_AUDIENCE,
            "global_id": str(parse_global_id(claims["global_id"])),
            "source_session_id": str(source),
            "source_provider": provider.value,
            "shop_origin": claims["shop_origin"],
        },
    )
    return {
        "token": scoped,
        "global_id": str(parse_global_id(claims["global_id"])),
        "expires_at": now + ttl,
    }


def shop_scope_gateway_allowed(
    method: str, path: str, token: str, origin: str | None
) -> bool:
    (
        'TEST gateway can only forward explicitly scoped, signed Shop '
        'requests.\n'
        '\n'
        '    Route handlers still revalidate the active native source '
        'session and\n'
        '    exact owner before any read or operation. This is not '
        'native auth.\n'
        '    '
    )
    if not token:
        return False
    try:
        if (method, path) == (
            "POST",
            "/api/shopfront/session/exchange",
        ):
            decode_handoff_exchange(token, origin)
            return True
        allowed = {
            ("GET", "/api/shopfront/bootstrap"),
            ("GET", "/api/shopfront/profile"),
            ("GET", "/api/shopfront/catalog"),
            ("GET", "/api/shopfront/intent-status"),
            ("POST", "/api/shopfront/create-intent"),
            ("POST", "/api/shopfront/intent-abort"),
            ("POST", "/api/shopfront/intent-submitted"),
            ("POST", "/api/shopfront/primary-wallet"),
            ("POST", "/api/shopfront/wallet-proof"),
            ("POST", "/api/shopfront/wallet-bind"),
            ("POST", "/api/shopfront/purchase-efhc"),
        }
        if (method, path) not in allowed:
            return False
        claims = _decode(token, SHOP_SESSION_AUDIENCE)
        if not is_shop_session_claims(claims):
            return False
        _scope_origin(claims, origin, require_origin=method != "GET")
        _source_claims(claims)
        return True
    except ShopSessionError:
        return False
