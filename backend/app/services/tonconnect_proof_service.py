from __future__ import annotations

import asyncio
import base64
import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from hmac import compare_digest
from typing import cast
from urllib.parse import urlsplit

import httpx
from app.core.config_core import get_settings
from app.core.ton_request_admission import (
    admit_provider_request, assert_http_ticket_current, httpx_header_fence,
    record_provider_failure, record_provider_response,
)
from app.domain.ton_provider_schedule import Provider
from app.core.ton_provider_credentials import resolve_ton_provider_key
from app.core.logging_core import get_logger
from app.core.security_core import _get_secret_key
from app.core.utils_core import hmac_sha256_hex
from app.identity.ton_login_challenge import (
    TonLoginDomainError,
    canonicalize_ton_login_domain,
    resolve_ton_login_domain,
)
from app.identity.ton_proof_verification import (
    TonProofVerificationError,
    build_ton_proof_message,
    canonicalize_configured_ton_network,
    canonicalize_ton_network,
    decode_ton_signature,
    parse_ton_public_key,
    verify_ton_signature,
)
from app.identity.ton_wallet_key_resolver import create_wallet_key_resolver
from app.identity.types import parse_global_id, tg_id_from_provider
from app.integrations.ton_api_urls import ton_api_v2
from app.lib.time import utcnow
from app.lib.ton_address import ParsedAddress, TonAddressError
from app.lib.ton_address import (
    parse_ton_address as parse_canonical_ton_address,
)
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PublicKey,
)

TTL_MINUTES = 10
MAX_CLOCK_SKEW_SECONDS = 15 * 60
BINDING_PROOF_PREFIX = "efhc_bind_recover."  # Legacy verification only.
BINDING_PROOF_MAX_LENGTH = 768
BINDING_COMPACT_PROOF_PREFIX = "efhc_bind_compact."
BINDING_COMPACT_PROOF_MAX_LENGTH = 128
_BINDING_COMPACT_CONTEXT = "efhc.wallet.bind.compact.token\x00"
_BINDING_TOKEN_CONTEXT = "efhc.wallet.bind.recover.token\x00"
_BINDING_OWNER_CONTEXT = "efhc.wallet.bind.recover.owner\x00"
logger = get_logger(__name__)


class TonProofError(Exception):
    pass


class TonProofExpired(TonProofError):
    pass


class TonProofInvalid(TonProofError):
    pass


@dataclass(slots=True)
class TonProofPayloadOut:
    payload: str
    payload_token: str
    expires_at: datetime
    domain: str


@dataclass(slots=True)
class TonProofCheckOut:
    accepted: bool
    cryptographically_verified: bool
    reason: str


def _utcnow() -> datetime:
    return cast(datetime, utcnow())


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("utf-8").rstrip("=")


def _b64u_decode(value: str) -> bytes:
    pad = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode((value + pad).encode("utf-8"))


def _try_b64_decode(
    value: bytes,
    decoder: Callable[[bytes], bytes],
) -> bytes | None:
    try:
        return decoder(value)
    except (TypeError, ValueError):
        return None


def _b64_any_decode(value: str) -> bytes:
    txt = str(value or "").strip()
    if not txt:
        raise TonProofInvalid("BASE64_REQUIRED")
    padded = (txt + ("=" * (-len(txt) % 4))).encode("utf-8")
    decoders = (base64.b64decode, base64.urlsafe_b64decode)
    for decoder in decoders:
        decoded = _try_b64_decode(padded, decoder)
        if decoded is not None:
            return decoded
    raise TonProofInvalid("BASE64_INVALID")


def _resolve_domain(host: str | None) -> str:
    settings = get_settings()
    try:
        domain = resolve_ton_login_domain(
            environment=getattr(settings, "env_normalized", "local"),
            app_url=getattr(settings, "APP_URL", None),
            frontend_url=getattr(settings, "FRONTEND_URL", None),
            request_hostname=host,
        )
        return str(domain)
    except TonLoginDomainError as exc:
        raise TonProofInvalid(exc.reason) from exc


def _proof_domain(
    host: str | None, shop_scope: str | None
) -> str:
    if shop_scope is None:
        return _resolve_domain(host)
    try:
        return str(canonicalize_ton_login_domain(host or ""))
    except TonLoginDomainError as exc:
        raise TonProofInvalid(exc.reason) from exc


def _sign_payload(data: dict[str, object]) -> str:
    body = json.dumps(data, sort_keys=True, separators=(",", ":"))
    sig = hmac_sha256_hex(_get_secret_key(), body)
    enc = _b64u_encode(body.encode("utf-8"))
    return f"{enc}.{sig}"


def _unsign_payload(token: str) -> dict[str, object]:
    try:
        enc, sig = str(token).split(".", 1)
        raw = _b64u_decode(enc).decode("utf-8")
    except Exception as err:
        raise TonProofInvalid("INVALID_TOKEN") from err
    wanted = hmac_sha256_hex(_get_secret_key(), raw)
    if not re.fullmatch(r"[0-9a-f]{64}", sig) or not compare_digest(
        wanted, sig
    ):
        raise TonProofInvalid("INVALID_TOKEN_SIG")
    try:
        data = json.loads(raw)
    except Exception as err:
        raise TonProofInvalid("INVALID_TOKEN_BODY") from err
    if not isinstance(data, dict):
        raise TonProofInvalid("INVALID_TOKEN_BODY")
    return {str(key): value for key, value in data.items()}


def _binding_owner_tag(
    global_id: str, tg_id: int, nonce: str
) -> str:
    # The wallet sees no raw owner identifiers; tags differ by nonce.
    try:
        owner = str(parse_global_id(global_id))
        subject = str(tg_id_from_provider(tg_id))
    except ValueError as err:
        raise TonProofInvalid("BINDING_OWNER_INVALID") from err
    material = json.dumps(
        [owner, subject, nonce], separators=(",", ":")
    )
    return hmac_sha256_hex(
        _get_secret_key(), _BINDING_OWNER_CONTEXT + material
    )


def _compact_binding_signature(
    *, global_id: str, tg_id: int, domain: str, nonce: str, expiry: int
) -> str:
    # Reconstruct signed context from the authenticated request. The wallet
    # receives only the nonce, expiry and full HMAC, never raw owner data.
    material = json.dumps(
        [3, domain, nonce, expiry,
         _binding_owner_tag(global_id, tg_id, nonce), "-239"],
        separators=(",", ":"),
    )
    return hmac_sha256_hex(
        _get_secret_key(), _BINDING_COMPACT_CONTEXT + material
    )


def _binding_token(
    *, global_id: str, tg_id: int, domain: str, expires_at: datetime
) -> str:
    nonce = secrets.token_urlsafe(18)
    expiry = int(expires_at.timestamp())
    signature = _compact_binding_signature(
        global_id=global_id, tg_id=tg_id, domain=domain,
        nonce=nonce, expiry=expiry,
    )
    token = f"{BINDING_COMPACT_PROOF_PREFIX}{nonce}.{expiry}.{signature}"
    # The official SDK validates tonProof at connect(), in the browser.
    if len(token.encode("utf-8")) > BINDING_COMPACT_PROOF_MAX_LENGTH:
        raise TonProofInvalid("INVALID_TOKEN")
    return token


def _verify_binding_token(
    token: str,
    *,
    global_id: str | None,
    tg_id: int,
    host: str | None,
    network: str | None,
    shop_scope: str | None,
) -> dict[str, object]:
    if global_id is None or shop_scope is not None:
        raise TonProofInvalid("SCOPE_MISMATCH")
    if token.startswith(BINDING_COMPACT_PROOF_PREFIX):
        if len(token.encode("utf-8")) > BINDING_COMPACT_PROOF_MAX_LENGTH:
            raise TonProofInvalid("INVALID_TOKEN")
        compact = re.fullmatch(
            r"([A-Za-z0-9_-]{24})\.([1-9][0-9]{0,11})\.([0-9a-f]{64})",
            token.removeprefix(BINDING_COMPACT_PROOF_PREFIX),
        )
        if compact is None:
            raise TonProofInvalid("INVALID_TOKEN")
        nonce, expiry_text, signature = compact.groups()
        expiry = int(expiry_text)
        domain = _proof_domain(host, None)
        if network != "-239":
            raise TonProofInvalid("NETWORK_MISMATCH")
        wanted = _compact_binding_signature(
            global_id=global_id, tg_id=tg_id, domain=domain,
            nonce=nonce, expiry=expiry,
        )
        if not compare_digest(wanted, signature):
            raise TonProofInvalid("INVALID_TOKEN_SIG")
        if expiry < int(_utcnow().timestamp()):
            raise TonProofExpired("TOKEN_EXPIRED")
        return {"exp": expiry, "tg_id": tg_id,
                "domain": domain, "payload": token}

    # Previously issued recoverable proofs are accepted only under their exact
    # existing signature / owner / domain / expiry / network checks.
    if len(token) > BINDING_PROOF_MAX_LENGTH:
        raise TonProofInvalid("INVALID_TOKEN")
    body = token.removeprefix(BINDING_PROOF_PREFIX)
    match = re.fullmatch(r"([A-Za-z0-9_-]+)\.([0-9a-f]{64})", body)
    if match is None:
        raise TonProofInvalid("INVALID_TOKEN")
    encoded, signature = match.groups()
    wanted = hmac_sha256_hex(
        _get_secret_key(), _BINDING_TOKEN_CONTEXT + encoded
    )
    if not compare_digest(wanted, signature):
        raise TonProofInvalid("INVALID_TOKEN_SIG")
    try:
        raw = _b64u_decode(encoded).decode("utf-8")
        claims = json.loads(raw)
    except (ValueError, UnicodeError) as err:
        raise TonProofInvalid("INVALID_TOKEN_BODY") from err
    if (
        not isinstance(claims, dict)
        or set(claims) != {"v", "d", "n", "e", "o", "c"}
        or type(claims["v"]) is not int
        or claims["v"] != 2
        or type(claims["e"]) is not int
        or not isinstance(claims["n"], str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{24}", claims["n"])
        or not isinstance(claims["o"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", claims["o"])
        or not isinstance(claims["d"], str)
        or claims["c"] != "-239"
        or _b64u_encode(raw.encode("utf-8")) != encoded
        or json.dumps(
            claims, sort_keys=True, separators=(",", ":")
        ) != raw
    ):
        raise TonProofInvalid("INVALID_TOKEN_BODY")
    if claims["d"] != _proof_domain(host, None):
        raise TonProofInvalid("DOMAIN_MISMATCH")
    if network != claims["c"]:
        raise TonProofInvalid("NETWORK_MISMATCH")
    if claims["e"] < int(_utcnow().timestamp()):
        raise TonProofExpired("TOKEN_EXPIRED")
    owner_tag = _binding_owner_tag(global_id, tg_id, claims["n"])
    if not compare_digest(claims["o"], owner_tag):
        raise TonProofInvalid("BINDING_OWNER_MISMATCH")

    # The common verifier still checks the exact signed payload, domain,
    # timestamp, authoritative key, network and Ed25519 signature.
    return {
        "exp": claims["e"],
        "tg_id": tg_id,
        "domain": claims["d"],
        "payload": token,
    }


def parse_ton_address(value: object) -> ParsedAddress:
    """Использовать единый TON address resolver."""

    try:
        return parse_canonical_ton_address(value)
    except TonAddressError as exc:
        reason = str(exc) or "ADDRESS_INVALID"
        raise TonProofInvalid(reason) from exc


def _parse_public_key(value: str | None) -> bytes:
    txt = str(value or "").strip().lower()
    if txt.startswith("0x"):
        txt = txt[2:]
    if not txt:
        raise TonProofInvalid("PUBLIC_KEY_REQUIRED")
    try:
        out = bytes.fromhex(txt)
    except ValueError as err:
        raise TonProofInvalid("PUBLIC_KEY_INVALID") from err
    if len(out) != 32:
        raise TonProofInvalid("PUBLIC_KEY_INVALID")
    return out


def _verify_signature(
    *,
    public_key: bytes,
    signature: str,
    message_hash: bytes,
) -> None:
    sig = _b64_any_decode(signature)
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(
            sig,
            message_hash,
        )
    except InvalidSignature as err:
        raise TonProofInvalid("SIGNATURE_INVALID") from err
    except ValueError as err:
        raise TonProofInvalid("PUBLIC_KEY_INVALID") from err


def _candidate_api_bases() -> list[str]:
    settings = get_settings()
    seq: list[str] = []
    primary = ton_api_v2(settings.TON_API_BASE_URL)
    if primary:
        seq.append(primary)
    fb = str(getattr(settings, "TON_API_FALLBACK_URLS", "") or "")
    seq.extend([u.strip() for u in fb.split(",") if u.strip()])
    seq.extend(
        [
            "https://tonapi.io/v2",
            "https://toncenter.com/api/v2",
        ]
    )
    out: list[str] = []
    for item in seq:
        url = item.rstrip("/")
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and "testnet" not in (parsed.hostname + parsed.path).lower()
            and url not in out
        ):
            out.append(url)
    return out


async def _auth_headers(provider: Provider = "tonapi") -> dict[str, str]:
    key = await resolve_ton_provider_key(provider)
    if not key:
        return {}
    if provider == "toncenter":
        return {"X-API-Key": key}
    return {"Authorization": f"Bearer {key}"}


async def _queued_legacy_lookup(
    provider: Provider, url: str, *,
    payload: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
) -> dict[str, object]:
    """Keep legacy callers within the same physical queue and provider key."""
    headers = await _auth_headers(provider)
    ticket = await admit_provider_request(
        provider, interactive=True, authenticated=bool(headers),
    )

    async def fence(request: httpx.Request) -> None:
        await assert_http_ticket_current(ticket)
        request.extensions["trace"] = httpx_header_fence(
            ticket, check=assert_http_ticket_current,
        )

    try:
        async with httpx.AsyncClient(
            timeout=10.0, event_hooks={"request": [fence]},
        ) as client:
            if payload is not None:
                resp = await client.post(url, json=payload, headers=headers)
            else:
                resp = await client.get(url, params=params, headers=headers)
    except BaseException:
        await asyncio.shield(record_provider_failure(ticket))
        raise
    await asyncio.shield(record_provider_response(
        provider, resp.status_code, resp.headers.get("Retry-After"), ticket=ticket,
    ))
    resp.raise_for_status()
    return cast(dict[str, object], resp.json())


def _extract_nested(obj: object, keys: tuple[str, ...]) -> str | None:
    cur = obj
    for key in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    if cur is None:
        return None
    txt = str(cur).strip()
    return txt or None


def _object_to_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        txt = value.strip()
        if not txt:
            return None
        try:
            return int(txt)
        except ValueError:
            return None
    return None


def _parse_tonapi_stateinit(
    data: dict[str, object],
) -> tuple[str, str] | None:
    variants = [data, data.get("result")]
    for item in variants:
        if not isinstance(item, dict):
            continue
        addr = _extract_nested(item, ("address",))
        pub = _extract_nested(item, ("public_key",))
        if addr and pub:
            return addr, pub
    return None


def _parse_toncenter_pubkey(data: dict[str, object]) -> str | None:
    stack = data.get("result")
    if isinstance(stack, dict):
        stack = stack.get("stack")
    if not isinstance(stack, list):
        return None
    for item in stack:
        if not isinstance(item, list) or len(item) < 2:
            continue
        value = str(item[1] or "").strip().lower()
        if value.startswith("0x"):
            value = value[2:]
        if value:
            return value.zfill(64)
    return None


async def _tonapi_stateinit_lookup(
    *,
    base: str,
    state_init: str,
) -> tuple[str, str] | None:
    if "tonapi" not in base:
        return None
    endpoint = base.rstrip("/")
    if not endpoint.endswith("/v2"):
        endpoint = endpoint + "/v2"
    url = endpoint + "/tonconnect/stateinit"
    data = await _queued_legacy_lookup(
        "tonapi", url, payload={"state_init": state_init},
    )
    return _parse_tonapi_stateinit(data)


async def _toncenter_get_public_key(
    *,
    base: str,
    address: str,
) -> str | None:
    if "toncenter" not in base:
        return None
    url = base.rstrip("/") + "/runGetMethod"
    params = {
        "address": address,
        "method": "get_public_key",
        "stack": "[]",
    }
    data = await _queued_legacy_lookup("toncenter", url, params=params)
    return _parse_toncenter_pubkey(data)


async def _resolve_public_key(
    *,
    address: str,
    state_init: str | None,
) -> tuple[bytes | None, str]:
    (
        'Получить authoritative public key только из verified '
        'state-init.'
    )
    if not state_init:
        raise TonProofInvalid("STATE_INIT_REQUIRED")
    settings = get_settings()
    try:
        configured_network = canonicalize_configured_ton_network(
            settings.TON_NETWORK
        )
        resolver = create_wallet_key_resolver(
            base_url=str(settings.TON_API_BASE_URL),
            api_key=await resolve_ton_provider_key("tonapi"),
            configured_network=str(settings.TON_NETWORK),
        )
        material = await resolver.resolve(
            state_init=state_init,
            address=parse_ton_address(address).raw,
            network=configured_network,
        )
    except TonProofVerificationError as err:
        raise TonProofInvalid(err.reason) from err
    return material.public_key, material.source


def issue_payload(
    *,
    tg_id: int,
    host: str | None,
    shop_scope: str | None = None,
    binding_global_id: str | None = None,
) -> TonProofPayloadOut:
    now = _utcnow()
    exp = now + timedelta(minutes=TTL_MINUTES)
    domain = _proof_domain(host, shop_scope)
    if binding_global_id is not None:
        if shop_scope is not None:
            raise TonProofInvalid("SCOPE_MISMATCH")
        try:
            canonicalize_configured_ton_network(
                get_settings().TON_NETWORK
            )
        except TonProofVerificationError as err:
            raise TonProofInvalid(err.reason) from err
        token = _binding_token(
            global_id=binding_global_id,
            tg_id=tg_id,
            domain=domain,
            expires_at=exp,
        )
        return TonProofPayloadOut(
            payload=token,
            payload_token=token,
            expires_at=exp,
            domain=domain,
        )
    payload = f"efhc_tp_{secrets.token_urlsafe(18)}"
    token = _sign_payload(
        {
            "v": 1,
            "tg_id": int(tg_id),
            "payload": payload,
            "domain": domain,
            "exp": int(exp.timestamp()),
            **({"shop_scope": shop_scope} if shop_scope else {}),
        }
    )
    return TonProofPayloadOut(
        payload=payload,
        payload_token=token,
        expires_at=exp,
        domain=domain,
    )



# This scope is separate from the legacy Telegram-tagged compact token.
# The wire shape remains recoverable by the installed official SDK handoff.
_OWNER_BOUND_CONTEXT = "efhc.wallet.bind.session.owner\x00"


def _owner_binding_scope(
    *, session_scope: str | None, shop_scope: str | None
) -> tuple[str, str]:
    if session_scope is not None and shop_scope is not None:
        raise TonProofInvalid("SCOPE_MISMATCH")
    if session_scope is not None:
        if not re.fullmatch(
            r"[0-9a-f]{64}",
            session_scope,
        ):
            raise TonProofInvalid("SCOPE_MISMATCH")
        return "native", session_scope
    if shop_scope is not None and re.fullmatch(r"[0-9a-f]{64}", shop_scope):
        return "shop", shop_scope
    raise TonProofInvalid("SCOPE_MISMATCH")


def _owner_binding_signature(
    *,
    global_id: str,
    session_scope: str | None,
    shop_scope: str | None,
    domain: str,
    nonce: str,
    expiry: int,
) -> str:
    try:
        owner = str(parse_global_id(global_id))
    except ValueError as err:
        raise TonProofInvalid("BINDING_OWNER_INVALID") from err
    kind, scope = _owner_binding_scope(
        session_scope=session_scope, shop_scope=shop_scope
    )
    material = json.dumps(
        [owner, kind, scope, domain, nonce, expiry, "-239"],
        separators=(",", ":"),
    )
    return hmac_sha256_hex(_get_secret_key(), _OWNER_BOUND_CONTEXT + material)


def issue_owner_payload(
    *,
    global_id: str,
    host: str | None,
    session_scope: str | None = None,
    shop_scope: str | None = None,
) -> TonProofPayloadOut:
    """Issue a wallet proof bound to one authenticated EFHC owner and scope."""
    try:
        canonicalize_configured_ton_network(get_settings().TON_NETWORK)
    except TonProofVerificationError as err:
        raise TonProofInvalid(err.reason) from err
    domain = _proof_domain(host, shop_scope)
    expires_at = _utcnow() + timedelta(minutes=TTL_MINUTES)
    expiry = int(expires_at.timestamp())
    nonce = secrets.token_urlsafe(18)
    signature = _owner_binding_signature(
        global_id=global_id, session_scope=session_scope,
        shop_scope=shop_scope, domain=domain, nonce=nonce, expiry=expiry,
    )
    token = f"{BINDING_COMPACT_PROOF_PREFIX}{nonce}.{expiry}.{signature}"
    if len(token.encode("utf-8")) > BINDING_COMPACT_PROOF_MAX_LENGTH:
        raise TonProofInvalid("INVALID_TOKEN")
    return TonProofPayloadOut(token, token, expires_at, domain)


def _verify_owner_binding_token(
    token: str,
    *,
    global_id: str | None,
    session_scope: str | None,
    shop_scope: str | None,
    host: str | None,
    network: str | None,
) -> dict[str, object]:
    if global_id is None:
        raise TonProofInvalid("SCOPE_MISMATCH")
    if (
        not isinstance(token, str)
        or not token.startswith(BINDING_COMPACT_PROOF_PREFIX)
        or len(token.encode("utf-8")) > BINDING_COMPACT_PROOF_MAX_LENGTH
    ):
        raise TonProofInvalid("INVALID_TOKEN")
    match = re.fullmatch(
        r"([A-Za-z0-9_-]{24})\.([1-9][0-9]{0,11})\.([0-9a-f]{64})",
        token.removeprefix(BINDING_COMPACT_PROOF_PREFIX),
    )
    if match is None:
        raise TonProofInvalid("INVALID_TOKEN")
    nonce, expiry_text, signature = match.groups()
    expiry = int(expiry_text)
    if network != "-239":
        raise TonProofInvalid("NETWORK_MISMATCH")
    domain = _proof_domain(host, shop_scope)
    wanted = _owner_binding_signature(
        global_id=global_id, session_scope=session_scope,
        shop_scope=shop_scope, domain=domain, nonce=nonce, expiry=expiry,
    )
    if not compare_digest(wanted, signature):
        raise TonProofInvalid("INVALID_TOKEN_SIG")
    return {
        "exp": expiry, "domain": domain, "payload": token,
        "shop_scope": shop_scope,
    }


async def check_owner_proof(
    *,
    global_id: str,
    host: str | None,
    address: str,
    payload_token: str,
    proof: dict[str, object],
    public_key: str | None,
    network: str | None = None,
    session_scope: str | None = None,
    shop_scope: str | None = None,
) -> TonProofCheckOut:
    """Only accept the owner-bound proof; never fall back to legacy tags."""
    return await check_proof(
        tg_id=None, host=host, address=address,
        payload_token=payload_token, proof=proof, public_key=public_key,
        network=network, shop_scope=shop_scope,
        binding_global_id=global_id, owner_session_scope=session_scope,
        _owner_binding=True,
    )


async def check_proof(
    *,
    tg_id: int | None,
    host: str | None,
    address: str,
    payload_token: str,
    proof: dict[str, object],
    public_key: str | None,
    network: str | None = None,
    shop_scope: str | None = None,
    binding_global_id: str | None = None,
    owner_session_scope: str | None = None,
    _owner_binding: bool = False,
) -> TonProofCheckOut:
    if _owner_binding:
        token = _verify_owner_binding_token(
            payload_token,
            global_id=binding_global_id,
            session_scope=owner_session_scope,
            shop_scope=shop_scope,
            host=host,
            network=network,
        )
    else:
        if tg_id is None or owner_session_scope is not None:
            raise TonProofInvalid("SCOPE_MISMATCH")
        if isinstance(payload_token, str) and payload_token.startswith(
            (BINDING_COMPACT_PROOF_PREFIX, BINDING_PROOF_PREFIX)
        ):
            token = _verify_binding_token(
                payload_token,
                global_id=binding_global_id,
                tg_id=tg_id,
                host=host,
                network=network,
                shop_scope=shop_scope,
            )
        else:
            token = _unsign_payload(payload_token)
    if token.get("shop_scope") != shop_scope:
        raise TonProofInvalid("SCOPE_MISMATCH")
    exp = _object_to_int(token.get("exp", 0))
    if exp is None:
        raise TonProofInvalid("INVALID_TOKEN_BODY")
    if not _owner_binding:
        token_tg_id = _object_to_int(token.get("tg_id", 0))
        if token_tg_id is None:
            raise TonProofInvalid("INVALID_TOKEN_BODY")
        if token_tg_id != tg_id:
            raise TonProofInvalid("TG_ID_MISMATCH")
    now_ts = int(_utcnow().timestamp())
    if exp < now_ts:
        raise TonProofExpired("TOKEN_EXPIRED")
    expected_domain = str(token.get("domain", "") or "")
    host_domain = _proof_domain(host, shop_scope)
    if (
        expected_domain
        and host_domain
        and host_domain != expected_domain
    ):
        raise TonProofInvalid("DOMAIN_MISMATCH")
    parsed_addr = parse_ton_address(address)
    settings = get_settings()
    try:
        configured_network = canonicalize_configured_ton_network(
            settings.TON_NETWORK
        )
        if network is None:
            canonical_network = configured_network
        else:
            canonical_network = canonicalize_ton_network(network)
        if canonical_network != configured_network:
            raise TonProofInvalid("NETWORK_MISMATCH")
    except TonProofVerificationError as err:
        raise TonProofInvalid(err.reason) from err
    payload = str(proof.get("payload", "") or "")
    if payload != str(token.get("payload", "") or ""):
        raise TonProofInvalid("PAYLOAD_MISMATCH")
    domain = proof.get("domain")
    if not isinstance(domain, dict):
        raise TonProofInvalid("DOMAIN_REQUIRED")
    proof_domain = str(domain.get("value", "") or "").lower().strip()
    if expected_domain and proof_domain != expected_domain:
        raise TonProofInvalid("PROOF_DOMAIN_MISMATCH")
    length_bytes = _object_to_int(domain.get("lengthBytes", 0))
    if length_bytes is None:
        raise TonProofInvalid("PROOF_DOMAIN_LENGTH_MISMATCH")
    if length_bytes != len(proof_domain.encode("utf-8")):
        raise TonProofInvalid("PROOF_DOMAIN_LENGTH_MISMATCH")
    timestamp = _object_to_int(proof.get("timestamp", 0))
    if timestamp is None:
        raise TonProofInvalid("TIMESTAMP_INVALID")
    if abs(now_ts - timestamp) > MAX_CLOCK_SKEW_SECONDS:
        raise TonProofInvalid("TIMESTAMP_EXPIRED")
    signature = str(proof.get("signature", "") or "")
    if not signature:
        raise TonProofInvalid("SIGNATURE_REQUIRED")
    state_init = str(proof.get("state_init", "") or "").strip() or None
    resolved_key, source = await _resolve_public_key(
        address=address,
        state_init=state_init,
    )
    if resolved_key is None:
        raise TonProofInvalid("PUBLIC_KEY_UNRESOLVED")
    # The SDK Account.publicKey is optional. The independently resolved
    # key remains mandatory, and any supplied key must match it.
    if public_key is not None:
        try:
            client_key = parse_ton_public_key(public_key)
        except TonProofVerificationError as err:
            raise TonProofInvalid(err.reason) from err
        if resolved_key != client_key:
            raise TonProofInvalid("PUBLIC_KEY_MISMATCH")
    msg_hash = build_ton_proof_message(
        address=parsed_addr,
        domain=proof_domain,
        timestamp=timestamp,
        payload=payload,
    )
    try:
        verify_ton_signature(
            public_key=resolved_key,
            signature=decode_ton_signature(signature),
            message=msg_hash,
        )
    except TonProofVerificationError as err:
        raise TonProofInvalid(err.reason) from err
    return TonProofCheckOut(
        accepted=True,
        cryptographically_verified=True,
        reason="PROOF_VERIFIED:" + source,
    )
