from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from app.services import tonconnect_proof_service as service
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)


@pytest.mark.asyncio
async def test_tonproof_verifies_domain_network_message_and_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 7, 20, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(service, "_utcnow", lambda: now)
    monkeypatch.setattr(service, "_get_secret_key", lambda: "unit-secret")
    issued = service.issue_payload(tg_id=1001, host="efhc.app")
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    address = "0:" + ("11" * 32)
    parsed = service.parse_ton_address(address)
    timestamp = int(now.timestamp())
    message = service.build_ton_proof_message(
        address=parsed,
        domain="efhc.app",
        timestamp=timestamp,
        payload=issued.payload,
    )
    signature = base64.b64encode(
        private_key.sign(message),
    ).decode("ascii")

    async def resolve_public_key(**_kwargs):
        return public_key, "unit_resolved_key"

    monkeypatch.setattr(
        service,
        "_resolve_public_key",
        resolve_public_key,
    )
    out = await service.check_proof(
        tg_id=1001,
        host="efhc.app",
        address=address,
        payload_token=issued.payload_token,
        proof={
            "timestamp": timestamp,
            "domain": {
                "lengthBytes": len("efhc.app"),
                "value": "efhc.app",
            },
            "signature": signature,
            "payload": issued.payload,
            "state_init": None,
        },
        public_key=public_key.hex(),
    )
    assert out.accepted is True
    assert out.cryptographically_verified is True
    assert out.reason == "PROOF_VERIFIED:unit_resolved_key"


@pytest.mark.asyncio
async def test_tonproof_rejects_wrong_domain_before_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 7, 20, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(service, "_utcnow", lambda: now)
    monkeypatch.setattr(service, "_get_secret_key", lambda: "unit-secret")
    issued = service.issue_payload(tg_id=1001, host="efhc.app")
    with pytest.raises(
        service.TonProofInvalid,
        match="PROOF_DOMAIN_MISMATCH",
    ):
        await service.check_proof(
            tg_id=1001,
            host="efhc.app",
            address="0:" + ("11" * 32),
            payload_token=issued.payload_token,
            proof={
                "timestamp": int(now.timestamp()),
                "domain": {
                    "lengthBytes": len("evil.example"),
                    "value": "evil.example",
                },
                "signature": base64.b64encode(b"0" * 64).decode(),
                "payload": issued.payload,
                "state_init": None,
            },
            public_key="22" * 32,
        )


def test_proof_lookup_never_falls_back_to_testnet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(
        TON_API_BASE_URL="https://tonapi.io",
        TON_API_FALLBACK_URLS="https://testnet.toncenter.com/api/v" + "2,https://toncenter.com/api/v" + "2",
    ))
    assert service._candidate_api_bases() == ["https://tonapi.io/v" + "2", "https://toncenter.com/api/v" + "2"]


@pytest.mark.asyncio
async def test_shop_proof_capability_cannot_cross_source_or_native_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 7, 20, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(service, "_utcnow", lambda: now)
    monkeypatch.setattr(service, "_get_secret_key", lambda: "unit-secret")
    scope = "a" * 64
    issued = service.issue_payload(
        tg_id=1001, host="shop.example", shop_scope=scope,
    )
    assert issued.domain == "shop.example"
    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    address = "0:" + "11" * 32
    timestamp = int(now.timestamp())
    message = service.build_ton_proof_message(
        address=service.parse_ton_address(address),
        domain=issued.domain, timestamp=timestamp,
        payload=issued.payload,
    )

    async def resolve_public_key(**_kwargs):
        return public_key, "unit_resolved_key"

    monkeypatch.setattr(service, "_resolve_public_key", resolve_public_key)
    args = {
        "tg_id": 1001, "host": "shop.example", "address": address,
        "payload_token": issued.payload_token,
        "proof": {
            "timestamp": timestamp,
            "domain": {"lengthBytes": len(issued.domain),
                       "value": issued.domain},
            "signature": base64.b64encode(
                private_key.sign(message)
            ).decode("ascii"),
            "payload": issued.payload,
            "state_init": None,
        },
        "public_key": public_key.hex(),
        "network": "-239",
    }
    for wrong in (None, "b" * 64):
        with pytest.raises(service.TonProofInvalid, match="SCOPE_MISMATCH"):
            await service.check_proof(**args, shop_scope=wrong)
    native = service.issue_payload(tg_id=1001, host="efhc.app")
    with pytest.raises(service.TonProofInvalid, match="SCOPE_MISMATCH"):
        await service.check_proof(
            **{**args, "payload_token": native.payload_token}, shop_scope=scope
        )
    for sdk_key in (public_key.hex(), None):
        result = await service.check_proof(
            **{**args, "public_key": sdk_key}, shop_scope=scope,
        )
        assert result.cryptographically_verified

    with pytest.raises(service.TonProofInvalid, match="PUBLIC_KEY_MISMATCH"):
        await service.check_proof(
            **{**args, "public_key": "ff" * 32}, shop_scope=scope,
        )

    async def unresolved_key(**_kwargs):
        return None, "unit_unresolved_key"

    monkeypatch.setattr(service, "_resolve_public_key", unresolved_key)
    for sdk_key in (public_key.hex(), None):
        with pytest.raises(
            service.TonProofInvalid, match="PUBLIC_KEY_UNRESOLVED"
        ):
            await service.check_proof(
                **{**args, "public_key": sdk_key}, shop_scope=scope,
            )


@pytest.mark.asyncio
async def test_binding_recovers_proof_after_storage_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 7, 20, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(service, "_utcnow", lambda: now)
    monkeypatch.setattr(service, "_get_secret_key", lambda: "unit-secret")
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", env_normalized="local",
        APP_URL="", FRONTEND_URL="",
    ))
    owner = "1234567890"
    subject = 1001
    domain = "efhc.app"
    issued = service.issue_payload(
        tg_id=subject, host=domain, binding_global_id=owner,
    )
    token = issued.payload
    assert issued.payload_token == token
    assert token.startswith(service.BINDING_COMPACT_PROOF_PREFIX)
    assert len(token.encode("utf-8")) == 118
    assert len(token.encode("utf-8")) <= 128
    prefix, nonce, expiry, sig = token.split(".")
    assert prefix == "efhc_bind_compact"
    assert len(nonce) == 24 and len(sig) == 64
    assert expiry == str(int(issued.expires_at.timestamp()))
    next_token = service.issue_payload(
        tg_id=subject, host=domain, binding_global_id=owner,
    ).payload
    assert next_token.split(".")[1] != nonce

    private_key = Ed25519PrivateKey.generate()
    public_key = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    address = "0:" + "11" * 32
    timestamp = int(now.timestamp())
    message = service.build_ton_proof_message(
        address=service.parse_ton_address(address),
        domain=domain,
        timestamp=timestamp,
        payload=token,
    )
    proof = {
        "timestamp": timestamp,
        "domain": {"lengthBytes": len(domain), "value": domain},
        "signature": base64.b64encode(
            private_key.sign(message)
        ).decode("ascii"),
        "payload": token,
        "state_init": None,
    }

    async def resolve_public_key(**_kwargs):
        return public_key, "unit_resolved_key"

    monkeypatch.setattr(
        service, "_resolve_public_key", resolve_public_key
    )
    args = {
        "tg_id": subject, "host": domain, "address": address,
        # Only the SDK-returned signed payload survives the handoff.
        "payload_token": proof["payload"], "proof": proof,
        "public_key": public_key.hex(), "network": "-239",
        "binding_global_id": owner,
    }
    del issued
    for sdk_key in (public_key.hex(), None):
        result = await service.check_proof(**{**args, "public_key": sdk_key})
        assert result.accepted and result.cryptographically_verified

    forged = token[:-1] + ("0" if token[-1] != "0" else "1")
    failures = [
        ({"binding_global_id": "1234567891"}, "INVALID_TOKEN_SIG"),
        ({"tg_id": 1002}, "INVALID_TOKEN_SIG"),
        ({"host": "other.example"}, "INVALID_TOKEN_SIG"),
        ({"payload_token": token.replace(nonce, "x" * 24)}, "INVALID_TOKEN_SIG"),
        ({"network": "-3"}, "NETWORK_MISMATCH"),
        ({"network": None}, "NETWORK_MISMATCH"),
        ({"public_key": "ff" * 32}, "PUBLIC_KEY_MISMATCH"),
        ({"public_key": ""}, "PUBLIC_KEY_INVALID"),
        ({"binding_global_id": None}, "SCOPE_MISMATCH"),
        ({"shop_scope": "a" * 64}, "SCOPE_MISMATCH"),
        ({"payload_token": forged}, "INVALID_TOKEN_SIG"),
        ({"payload_token": token + "x" * 768}, "INVALID_TOKEN"),
        (
            {"proof": {**proof, "payload": next_token}},
            "PAYLOAD_MISMATCH",
        ),
        (
            {"proof": {
                **proof,
                "signature": base64.b64encode(b"0" * 64).decode(),
            }},
            "SIGNATURE_INVALID",
        ),
    ]
    for changes, reason in failures:
        with pytest.raises(service.TonProofInvalid, match=reason):
            await service.check_proof(**{**args, **changes})

    # A previously issued recoverable proof can still verify if actually
    # signed before the migration. We no longer issue its oversized payload.
    old_claims = {
        "v": 2, "d": domain, "n": nonce, "e": int(expiry),
        "o": service._binding_owner_tag(owner, subject, nonce), "c": "-239",
    }
    old_encoded = service._b64u_encode(json.dumps(
        old_claims, sort_keys=True, separators=(",", ":")
    ).encode("utf-8"))
    old_signature = service.hmac_sha256_hex(
        service._get_secret_key(), service._BINDING_TOKEN_CONTEXT + old_encoded
    )
    old_token = f"{service.BINDING_PROOF_PREFIX}{old_encoded}.{old_signature}"
    assert len(old_token.encode("utf-8")) > 128
    old_message = service.build_ton_proof_message(
        address=service.parse_ton_address(address),
        domain=domain, timestamp=timestamp, payload=old_token,
    )
    old_proof = {
        **proof, "payload": old_token,
        "signature": base64.b64encode(
            private_key.sign(old_message)
        ).decode("ascii"),
    }
    old_args = {**args, "payload_token": old_token, "proof": old_proof}
    assert (await service.check_proof(**old_args)).cryptographically_verified
    with pytest.raises(service.TonProofInvalid, match="BINDING_OWNER_MISMATCH"):
        await service.check_proof(**{**old_args, "binding_global_id": "1234567891"})

    # Previously issued legacy proof remains usable with its exact token.
    legacy = service.issue_payload(tg_id=subject, host=domain)
    legacy_message = service.build_ton_proof_message(
        address=service.parse_ton_address(address),
        domain=domain,
        timestamp=timestamp,
        payload=legacy.payload,
    )
    legacy_proof = {
        **proof,
        "payload": legacy.payload,
        "signature": base64.b64encode(
            private_key.sign(legacy_message)
        ).decode("ascii"),
    }
    legacy_result = await service.check_proof(**{
        **args, "payload_token": legacy.payload_token,
        "proof": legacy_proof,
    })
    assert legacy_result.cryptographically_verified

    monkeypatch.setattr(
        service, "_utcnow", lambda: now + timedelta(minutes=11)
    )
    with pytest.raises(service.TonProofExpired, match="TOKEN_EXPIRED"):
        await service.check_proof(**args)


@pytest.mark.asyncio
async def test_owner_bound_proof_needs_exact_session_or_shop_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime(2026, 7, 20, 12, 0, tzinfo=UTC)
    monkeypatch.setattr(service, "_utcnow", lambda: now)
    monkeypatch.setattr(service, "_get_secret_key", lambda: "unit-secret")
    monkeypatch.setattr(service, "get_settings", lambda: SimpleNamespace(
        TON_NETWORK="mainnet", env_normalized="local",
        APP_URL="", FRONTEND_URL="",
    ))
    owner = "1234567890"
    scope = "a" * 64
    domain = "efhc.app"
    issued = service.issue_owner_payload(
        global_id=owner, host=domain, session_scope=scope,
    )
    assert issued.payload == issued.payload_token
    assert issued.payload.startswith(service.BINDING_COMPACT_PROOF_PREFIX)
    assert len(issued.payload.encode("utf-8")) <= 128
    assert owner not in issued.payload
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    address = "0:" + "11" * 32
    timestamp = int(now.timestamp())

    async def resolve_key(**_kwargs):
        return public, "test_resolved_key"

    monkeypatch.setattr(service, "_resolve_public_key", resolve_key)

    def arguments(payload):
        message = service.build_ton_proof_message(
            address=service.parse_ton_address(address), domain=domain,
            timestamp=timestamp, payload=payload.payload,
        )
        return dict(
            global_id=owner, host=domain, address=address,
            payload_token=payload.payload_token, public_key=None, network="-239",
            proof={"timestamp": timestamp,
                   "domain": {"lengthBytes": len(domain), "value": domain},
                   "signature": base64.b64encode(private.sign(message)).decode(),
                   "payload": payload.payload},
        )

    args = arguments(issued)
    assert (await service.check_owner_proof(
        **args, session_scope=scope
    )).cryptographically_verified
    for change, reason in (
        ({"global_id": "1234567891", "session_scope": scope}, "INVALID_TOKEN_SIG"),
        ({"session_scope": "b" * 64}, "INVALID_TOKEN_SIG"),
        ({"shop_scope": scope}, "INVALID_TOKEN_SIG"),
        ({"session_scope": scope, "shop_scope": scope}, "SCOPE_MISMATCH"),
        ({"session_scope": scope, "network": "-3"}, "NETWORK_MISMATCH"),
    ):
        with pytest.raises(service.TonProofInvalid, match=reason):
            await service.check_owner_proof(**{**args, **change})
    shop = service.issue_owner_payload(
        global_id=owner, host=domain, shop_scope=scope,
    )
    shop_args = arguments(shop)
    assert (await service.check_owner_proof(
        **shop_args, shop_scope=scope
    )).cryptographically_verified
    with pytest.raises(service.TonProofInvalid, match="INVALID_TOKEN_SIG"):
        await service.check_owner_proof(**shop_args, session_scope=scope)
    old = service.issue_payload(
        tg_id=1001, host=domain, binding_global_id=owner,
    )
    with pytest.raises(service.TonProofInvalid, match="INVALID_TOKEN_SIG"):
        await service.check_owner_proof(
            **arguments(old), session_scope=scope,
        )
    monkeypatch.setattr(service, "_utcnow", lambda: now + timedelta(minutes=11))
    with pytest.raises(service.TonProofExpired, match="TOKEN_EXPIRED"):
        await service.check_owner_proof(**args, session_scope=scope)
