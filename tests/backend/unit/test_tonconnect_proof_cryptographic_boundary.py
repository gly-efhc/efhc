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
    assert token.startswith(service.BINDING_PROOF_PREFIX)
    assert len(token) <= service.BINDING_PROOF_MAX_LENGTH
    encoded = token.split(".")[1]
    claims = json.loads(service._b64u_decode(encoded))
    assert set(claims) == {"v", "d", "n", "e", "o", "c"}
    assert claims["v"] == 2
    assert claims["d"] == domain
    assert claims["c"] == "-239"
    assert owner not in claims.values()
    assert subject not in claims.values()
    next_token = service.issue_payload(
        tg_id=subject, host=domain, binding_global_id=owner,
    ).payload
    next_claims = json.loads(
        service._b64u_decode(next_token.split(".")[1])
    )
    assert next_claims["o"] != claims["o"]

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
    result = await service.check_proof(**args)
    assert result.accepted and result.cryptographically_verified

    forged = token[:-1] + ("0" if token[-1] != "0" else "1")
    failures = [
        ({"binding_global_id": "1234567891"}, "BINDING_OWNER_MISMATCH"),
        ({"tg_id": 1002}, "BINDING_OWNER_MISMATCH"),
        ({"host": "other.example"}, "DOMAIN_MISMATCH"),
        ({"network": "-3"}, "NETWORK_MISMATCH"),
        ({"network": None}, "NETWORK_MISMATCH"),
        ({"public_key": None}, "PUBLIC_KEY_INVALID"),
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
