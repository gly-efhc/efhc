"""Synthetic and public standard-code BoC proof fallback vectors."""
from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from app.core.ton_request_admission import ProviderAdmissionUnavailable
from app.identity import ton_proof_verification as proof_module
from app.identity import ton_wallet_key_resolver as key_module
from app.identity.ton_proof_verification import (
    TonApiStateInitResolver,
    TonProofData,
    TonProofVerificationError,
    TonProofVerificationService,
    TonWalletKeyMaterial,
    build_ton_proof_message,
)
from app.identity.ton_wallet_key_resolver import (
    FailoverWalletKeyResolver,
    TonCenterWalletKeyResolver,
)
from app.integrations.ton_jetton_body import _Cell, _ordinary_commitments
from app.integrations.ton_sdk_transport import ToncenterSdkReader
from app.lib.ton_address import parse_ton_address
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from toncenter.rest import ToncenterRestClient
from tests.support.ton_proof_vectors import (
    FakeChallengeConsumer,
    TON_PROOF_CHALLENGE_ID,
    TON_PROOF_DOMAIN,
    TON_PROOF_NOW,
    TON_PROOF_PAYLOAD,
)

# Public compiled code from the MIT-licensed @ton/ton wallet SDK and
# TON's official WalletTg integration guide. The reviewed code hashes and
# layouts are documented in the official wallet history and resolver.
# Actual BoCs are binary fixtures, not generated or substituted code.
_FIXTURES = Path(__file__).parent / "fixtures" / "ton-wallet"


def _code_fixture(name: str) -> str:
    return base64.b64encode((_FIXTURES / name).read_bytes()).decode("ascii")


_SUBWALLET_CODE = _code_fixture("subwallet-contract.boc")
_PLUGIN_CODE = _code_fixture("plugin-contract.boc")
_EXTENSION_CODE = _code_fixture("extension-contract.boc")
_ROTATING_CODE = _code_fixture("rotating-contract.boc")
_KEY = bytes.fromhex("11" * 32)
_ROTATED_KEY = bytes.fromhex("22" * 32)
_WALLET_ID = 0x7FFF7F11


def _bits(value: int, length: int) -> str:
    return f"{value:0{length}b}"


def _fixture_boc(cells: list[_Cell]) -> str:
    # Test-only ordinary one-root fixture framing.
    items = []
    for cell in cells:
        bits = cell.bits
        length = len(bits)
        if length % 8:
            bits += "1" + "0" * (7 - length % 8)
        raw = int(bits, 2).to_bytes(len(bits) // 8, "big") if bits else b""
        items.append(
            bytes([len(cell.refs), length // 8 + (length + 7) // 8])
            + raw + bytes(cell.refs)
        )
    body = b"".join(items)
    return base64.b64encode(
        bytes.fromhex("b5ee9c72") + bytes([1, 2, len(cells), 1, 0])
        + len(body).to_bytes(2, "big") + b"\x00" + body
    ).decode("ascii")


def _fixed_data(key: bytes, *, seqno: int = 0) -> _Cell:
    return _Cell(
        _bits(seqno, 32) + _bits(_WALLET_ID, 32)
        + _bits(int.from_bytes(key, "big"), 256), (),
    )


def _wallet(
    code: str, *, tg: bool = False, public_key: bytes = _KEY,
    layout: str = "fixed_subwallet",
) -> tuple[str, str]:
    code_cells = key_module._boc_cells(code)
    data = _fixed_data(public_key)
    if tg:
        data = _Cell("00000000" + data.bits, ())
    elif layout == "fixed_plugins":
        data = _Cell(data.bits + "0", ())
    elif layout == "fixed_extensions":
        data = _Cell("1" + data.bits + "0", ())
    cells = [_Cell("00110", (1, 1 + len(code_cells)))]
    cells += [_Cell(cell.bits, tuple(ref + 1 for ref in cell.refs))
              for cell in code_cells]
    cells.append(data)
    address = "0:" + _ordinary_commitments(cells)[0][0].hex()
    return _fixture_boc(cells), address


class FakeReader:
    def __init__(self, *, account: dict, getter: dict | None = None):
        self.account = account
        self.getter = getter
        self.calls: list[tuple] = []

    async def masterchain_head(self):
        self.calls.append(("head",))
        return {"last": {"workchain": -1, "shard": "8000000000000000",
                         "seqno": 123, "global_id": -239}}

    async def historical_account_state(self, address: str, *, seqno: int):
        self.calls.append(("account", address, seqno))
        return self.account

    async def wallet_proof_public_key(self, address: str, *, seqno: int):
        self.calls.append(("getter", address, seqno))
        assert self.getter is not None
        return self.getter


def _toncenter(monkeypatch: pytest.MonkeyPatch, reader: FakeReader):
    @asynccontextmanager
    async def open_reader(**kwargs):
        assert kwargs["network"] == "mainnet"
        assert kwargs["api_key"] == "fixture-toncenter-key"
        assert kwargs["interactive"] is True
        yield reader

    key = AsyncMock(return_value="fixture-toncenter-key")
    monkeypatch.setattr(key_module, "open_toncenter_reader", open_reader)
    monkeypatch.setattr(key_module, "resolve_ton_provider_key", key)
    return key


def _primary(monkeypatch: pytest.MonkeyPatch, status: int, response: object):
    class FakeClient:
        def __init__(self, **kwargs):
            self.hooks = kwargs['event_hooks']

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, endpoint, **kwargs):
            request = proof_module.httpx.Request("POST", endpoint)
            for hook in self.hooks["request"]:
                await hook(request)
            await request.extensions["trace"](
                "http11.send_request_headers.started", {},
            )
            assert kwargs["headers"] == {"Authorization": "Bearer fixture-primary"}
            request = httpx.Request("POST", endpoint)
            return httpx.Response(status, request=request, json=response)

    monkeypatch.setattr(proof_module.httpx, "AsyncClient", FakeClient)
    ticket = object()
    monkeypatch.setattr(proof_module, "admit_provider_request", AsyncMock(return_value=ticket))
    monkeypatch.setattr(proof_module, "assert_http_ticket_current", AsyncMock())
    observe = AsyncMock()
    observe.fixture_ticket = ticket
    monkeypatch.setattr(proof_module, "record_provider_response", observe)
    return observe


def _resolver() -> FailoverWalletKeyResolver:
    return FailoverWalletKeyResolver(
        primary=TonApiStateInitResolver(
            base_url="https://tonapi.io", api_key="fixture-primary",
            configured_network="mainnet",
        ),
        fallback=TonCenterWalletKeyResolver(configured_network="mainnet"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 403, 408, 429, 503])
async def test_transport_failure_uses_verified_subwallet(
    monkeypatch: pytest.MonkeyPatch, status: int,
) -> None:
    state_init, address = _wallet(_SUBWALLET_CODE)
    assert key_module._initial_wallet(state_init, address).layout == "fixed_subwallet"
    reader = FakeReader(account={
        "state": "active", "code": _SUBWALLET_CODE,
        "data": _fixture_boc([_fixed_data(_KEY, seqno=7)]),
    })
    key_loader = _toncenter(monkeypatch, reader)
    observed = _primary(monkeypatch, status, {"error": "fixture"})
    material = await _resolver().resolve(
        state_init=state_init, address=address, network="mainnet",
    )
    assert material == TonWalletKeyMaterial(
        address, _KEY, "mainnet", "toncenter_wallet_state",
    )
    assert reader.calls == [("head",), ("account", address, 123)]
    key_loader.assert_awaited_once_with("toncenter")
    observed.assert_awaited_once_with("tonapi", status, None, ticket=observed.fixture_ticket)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [
    "healthy", "wrong_address", "malformed", "bad_request", "unprocessable",
])
async def test_no_fallback_on_healthy_or_semantic_response(
    monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    state_init, address = _wallet(_SUBWALLET_CODE)
    reader = FakeReader(account={})
    key_loader = _toncenter(monkeypatch, reader)
    result = {"address": address, "public_key": _KEY.hex()}
    status = 200
    if kind == "wrong_address":
        result["address"] = "0:" + "ff" * 32
    elif kind == "malformed":
        result.pop("public_key")
    elif kind == "bad_request":
        status = 400
    elif kind == "unprocessable":
        status = 422
    _primary(monkeypatch, status, result)
    resolver = _resolver()
    if kind == "healthy":
        material = await resolver.resolve(
            state_init=state_init, address=address, network="mainnet",
        )
        assert material.source == "tonapi_state_init"
    else:
        with pytest.raises(TonProofVerificationError) as exc:
            await resolver.resolve(
                state_init=state_init, address=address, network="mainnet",
            )
        assert exc.value.reason in {
            "STATE_INIT_ADDRESS_MISMATCH", "STATE_INIT_RESOLUTION_INVALID",
        }
    assert reader.calls == []
    key_loader.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [
    "wrong_address", "inactive", "wrong_code", "wrong_key",
])
async def test_fallback_rejects_untrusted_wallet(
    monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    state_init, address = _wallet(_SUBWALLET_CODE)
    account = {
        "state": "active", "code": _SUBWALLET_CODE,
        "data": _fixture_boc([_fixed_data(_KEY)]),
    }
    if kind == "wrong_address":
        address = "0:" + "ff" * 32
    elif kind == "inactive":
        account["state"] = "uninitialized"
    elif kind == "wrong_code":
        account["code"] = _ROTATING_CODE
    elif kind == "wrong_key":
        account["data"] = _fixture_boc([_fixed_data(_ROTATED_KEY)])
    reader = FakeReader(account=account)
    _toncenter(monkeypatch, reader)
    with pytest.raises(TonProofVerificationError):
        await TonCenterWalletKeyResolver(
            configured_network="mainnet",
        ).resolve(state_init=state_init, address=address, network="mainnet")
    assert reader.calls == ([] if kind == "wrong_address" else [
        ("head",), ("account", address, 123),
    ])


@pytest.mark.asyncio
async def test_wallet_tg_uses_current_key_not_original_anchor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_init, address = _wallet(_ROTATING_CODE, tg=True)
    reader = FakeReader(
        account={"state": "active", "code": _ROTATING_CODE},
        getter={"exit_code": 0, "stack": [["num", "0x" + _ROTATED_KEY.hex()]]},
    )
    _toncenter(monkeypatch, reader)
    material = await TonCenterWalletKeyResolver(
        configured_network="mainnet",
    ).resolve(state_init=state_init, address=address, network="mainnet")
    assert material.public_key == _ROTATED_KEY != _KEY
    assert reader.calls == [
        ("head",), ("account", address, 123), ("getter", address, 123),
    ]


@pytest.mark.parametrize("layout", ["fixed_plugins", "fixed_extensions"])
def test_reviewed_fixed_layouts_extract_only_key_and_wallet_id(layout: str):
    bits = _fixed_data(_KEY).bits + "0"
    if layout == "fixed_extensions":
        bits = "1" + bits
    assert key_module._fixed_key(
        [_Cell(bits, ())], 0, layout,
    ) == (_WALLET_ID, _KEY)


@pytest.mark.parametrize("result", [
    {"exit_code": 1, "stack": [["num", "0x11"]]},
    {"exit_code": 0, "stack": [["num", "-1"]]},
    {"exit_code": 0, "stack": [["cell", "0x11"]]},
    {"exit_code": 0, "stack": [["num", "0x" + "1" * 65]]},
    {"exit_code": 0, "stack": [["num", "0x11"], ["num", "0x22"]]},
])
def test_wallet_tg_rejects_non_exact_getter(result: dict):
    with pytest.raises(ValueError):
        key_module._getter_key(result)

@pytest.mark.asyncio
async def test_fallback_key_must_verify_real_signature_before_challenge_consumption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private = Ed25519PrivateKey.generate()
    key = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw,
    )
    state_init, address = _wallet(_SUBWALLET_CODE, public_key=key)
    ts = int(TON_PROOF_NOW.timestamp())
    digest = build_ton_proof_message(
        address=parse_ton_address(address), domain=TON_PROOF_DOMAIN,
        timestamp=ts, payload=TON_PROOF_PAYLOAD,
    )
    reader = FakeReader(account={
        "state": "active", "code": _SUBWALLET_CODE,
        "data": _fixture_boc([_fixed_data(key)]),
    })
    _toncenter(monkeypatch, reader)
    _primary(monkeypatch, 429, {"error": "fixture"})
    consumer = FakeChallengeConsumer()
    verifier = TonProofVerificationService(
        challenge_consumer=consumer, key_resolver=_resolver(),
        configured_network="mainnet", clock=lambda: TON_PROOF_NOW,
    )

    async def prove(signature: bytes):
        return await verifier.verify(
            challenge_id=TON_PROOF_CHALLENGE_ID, address=address,
            network="-239", public_key=None, expected_domain=TON_PROOF_DOMAIN,
            proof=TonProofData(
                timestamp=ts, domain_length_bytes=len(TON_PROOF_DOMAIN),
                domain=TON_PROOF_DOMAIN,
                signature=base64.b64encode(signature).decode("ascii"),
                payload=TON_PROOF_PAYLOAD, state_init=state_init,
            ),
        )

    with pytest.raises(TonProofVerificationError) as exc:
        await prove(b"0" * 64)
    assert exc.value.reason == "SIGNATURE_INVALID"
    assert consumer.calls == []
    result = await prove(private.sign(digest))
    assert result.ton_wallet_id == address
    assert result.key_source == "toncenter_wallet_state"
    with pytest.raises(TonProofVerificationError) as exc:
        await prove(private.sign(digest))
    assert exc.value.reason == "CHALLENGE_NOT_CONSUMABLE"


@pytest.mark.asyncio
async def test_unknown_code_fails_before_toncenter_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cells = [_Cell("00110", (1, 2)), _Cell("10101010", ()), _fixed_data(_KEY)]
    state_init = _fixture_boc(cells)
    address = "0:" + _ordinary_commitments(cells)[0][0].hex()
    reader = FakeReader(account={})
    loader = _toncenter(monkeypatch, reader)
    with pytest.raises(TonProofVerificationError) as exc:
        await TonCenterWalletKeyResolver(configured_network="mainnet").resolve(
            state_init=state_init, address=address, network="mainnet",
        )
    assert exc.value.reason == "STATE_INIT_WALLET_UNSUPPORTED"
    loader.assert_not_awaited()
    assert reader.calls == []


@pytest.mark.asyncio
async def test_pinned_sdk_wallet_getter_only_exact_read_method(
    monkeypatch: pytest.MonkeyPatch,
):
    raw = {
        "gas_used": 1, "exit_code": 0, "stack": [["num", "0x11"]],
        "block_id": {"workchain": 0, "shard": "8000000000000000",
                     "seqno": 1, "root_hash": "11" * 32, "file_hash": "22" * 32},
        "last_transaction_id": {"lt": "1", "hash": "33" * 32},
    }
    # The real pinned SDK resource validates its own Pydantic response
    # model. Replace only the underlying HTTP request, never the resource.
    client = ToncenterRestClient(api_key="fixture-key", retry_policy=None)
    getter = AsyncMock(return_value={"ok": True, "result": raw})
    monkeypatch.setattr(client, "request", getter)
    reader = ToncenterSdkReader(client)
    address = "0:" + "11" * 32
    body = await reader.wallet_proof_public_key(address, seqno=123)
    assert body["stack"] == raw["stack"]
    assert key_module._getter_key(body) == bytes.fromhex("00" * 31 + "11")
    getter.assert_awaited_once()
    assert getter.await_args.args[0] == "POST"
    assert getter.await_args.args[1].endswith("/runGetMethod")
    assert getter.await_args.kwargs["body"] == {
        "address": address, "method": "get_public_key", "stack": [], "seqno": 123,
    }
    with pytest.raises(ValueError):
        await reader.wallet_proof_public_key(address, seqno=0)
    assert getter.await_count == 1

@pytest.mark.asyncio
async def test_shared_admission_failure_cannot_bypass_provider_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_init, address = _wallet(_SUBWALLET_CODE)
    reader = FakeReader(account={})
    key_loader = _toncenter(monkeypatch, reader)
    _primary(monkeypatch, 429, {"error": "fixture"})
    monkeypatch.setattr(proof_module, "admit_provider_request", AsyncMock(
        side_effect=ProviderAdmissionUnavailable("fixture shared gate"),
    ))
    with pytest.raises(TonProofVerificationError) as exc:
        await _resolver().resolve(
            state_init=state_init, address=address, network="mainnet",
        )
    assert exc.value.reason == "STATE_INIT_ADMISSION_UNAVAILABLE"
    key_loader.assert_not_awaited()
    assert reader.calls == []

@pytest.mark.asyncio
@pytest.mark.parametrize(("code", "layout"), [
    (_PLUGIN_CODE, "fixed_plugins"), (_EXTENSION_CODE, "fixed_extensions"),
])
async def test_official_plugin_extension_code_boc_and_active_wallet(
    monkeypatch: pytest.MonkeyPatch, code: str, layout: str,
):
    state_init, address = _wallet(code, layout=layout)
    initial = key_module._initial_wallet(state_init, address)
    assert initial.layout == layout
    active = _fixed_data(_KEY, seqno=3).bits + "0"
    if layout == "fixed_extensions":
        active = "1" + active
    reader = FakeReader(account={
        "state": "active", "code": code,
        "data": _fixture_boc([_Cell(active, ())]),
    })
    _toncenter(monkeypatch, reader)
    result = await TonCenterWalletKeyResolver(
        configured_network="mainnet",
    ).resolve(state_init=state_init, address=address, network="mainnet")
    assert result.public_key == _KEY
    assert reader.calls == [("head",), ("account", address, 123)]
