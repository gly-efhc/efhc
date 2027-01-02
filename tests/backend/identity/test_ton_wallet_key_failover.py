"""Synthetic and public standard-code BoC proof fallback vectors."""
from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from types import SimpleNamespace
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
from toncenter.rest.v2.models import RunGetMethodResult
from tests.support.ton_proof_vectors import (
    FakeChallengeConsumer,
    TON_PROOF_CHALLENGE_ID,
    TON_PROOF_DOMAIN,
    TON_PROOF_NOW,
    TON_PROOF_PAYLOAD,
)

# Public V3R2 code BoC from @ton/ton WalletContractV3R2 (MIT):
# https://github.com/ton-org/ton/blob/master/src/wallets/v3/r2.ts
_V3_CODE = (
    "te6cckEBAQEAcQAA3v8AIN0gggFMl7ohggEznLqxn3Gw7UTQ0x/THzHXC//jBOCk8mCD"
    "CNcYINMf0x/TH/gjE7vyY+1E0NMf0x/T/9FRMrryoVFEuvKiBPkBVBBV+RDyo/gAkyDX"
    "SpbTB9QC+wDo0QGkyMsfyx/L/8ntVBC9ba0="
)
# Public V4R2 / V5R1 code BoCs from @ton/ton (MIT).
# https://github.com/ton-org/ton/blob/master/src/wallets/v4/WalletContractV4.ts
_V4_CODE = (
    "te6ccgECFAEAAtQAART/APSkE/S88sgLAQIBIAIDAgFIBAUE+PKDCNcYINMf0x/T"
    "HwL4I7vyZO1E0NMf0x/T//QE0VFDuvKhUVG68qIF+QFUEGT5EPKj+AAkpMjLH1JA"
    "yx9SMMv/UhD0AMntVPgPAdMHIcAAn2xRkyDXSpbTB9QC+wDoMOAhwAHjACHAAuMA"
    "AcADkTDjDQOkyMsfEssfy/8QERITAubQAdDTAyFxsJJfBOAi10nBIJJfBOAC0x8h"
    "ghBwbHVnvSKCEGRzdHK9sJJfBeAD+kAwIPpEAcjKB8v/ydDtRNCBAUDXIfQEMFyB"
    "AQj0Cm+hMbOSXwfgBdM/yCWCEHBsdWe6kjgw4w0DghBkc3RyupJfBuMNBgcCASAI"
    "CQB4AfoA9AQw+CdvIjBQCqEhvvLgUIIQcGx1Z4MesXCAGFAEywUmzxZY+gIZ9ADL"
    "aRfLH1Jgyz8gyYBA+wAGAIpQBIEBCPRZMO1E0IEBQNcgyAHPFvQAye1UAXKwjiOC"
    "EGRzdHKDHrFwgBhQBcsFUAPPFiP6AhPLassfyz/JgED7AJJfA+ICASAKCwBZvSQr"
    "b2omhAgKBrkPoCGEcNQICEekk30pkQzmkD6f+YN4EoAbeBAUiYcVnzGEAgFYDA0A"
    "EbjJftRNDXCx+AA9sp37UTQgQFA1yH0BDACyMoHy//J0AGBAQj0Cm+hMYAIBIA4P"
    "ABmtznaiaEAga5Drhf/AABmvHfaiaEAQa5DrhY/AAG7SB/oA1NQi+QAFyMoHFcv/"
    "ydB3dIAYyMsFywIizxZQBfoCFMtrEszMyXP7AMhAFIEBCPRR8qcCAHCBAQjXGPoA"
    "0z/IVCBHgQEI9FHyp4IQbm90ZXB0gBjIywXLAlAGzxZQBPoCFMtqEssfyz/Jc/sA"
    "AgBsgQEI1xj6ANM/MFIkgQEI9Fnyp4IQZHN0cnB0gBjIywXLAlAFzxZQA/oCE8tq"
    "yx8Syz/Jc/sAAAr0AMntVA=="
)
# https://github.com/ton-org/ton/blob/master/src/wallets/v5r1/WalletContractV5R1.ts
_V5_CODE = base64.b64encode(bytes.fromhex(
    "b5ee9c7241021401000281000114ff00f4a413f4bcf2c80b01020120020d0201"
    "48030402dcd020d749c120915b8f6320d70b1f2082106578746ebd2182107369"
    "6e74bdb0925f03e082106578746eba8eb48020d72101d074d721fa4030fa44f8"
    "28fa443058bd915be0ed44d0810141d721f4058307f40e6fa1319130e18040d7"
    "21707fdb3ce03120d749810280b99130e070e2100f020120050c020120060902"
    "016e07080019adce76a2684020eb90eb85ffc00019af1df6a2684010eb90eb85"
    "8fc00201480a0b0017b325fb51341c75c875c2c7e00011b262fb513435c28020"
    "0019be5f0f6a2684080a0eb90fa02c0102f20e011e20d70b1f82107369676eba"
    "f2e08a7f0f01e68ef0eda2edfb218308d722028308d723208020d721d31fd31f"
    "d31fed44d0d200d31f20d31fd3ffd70a000af90140ccf9109a28945f0adb31e1"
    "f2c087df02b35007b0f2d0845125baf2e0855036baf2e086f823bbf2d0882292"
    "f800de01a47fc8ca00cb1f01cf16c9ed542092f80fde70db3cd81003f6eda2ed"
    "fb02f404216e926c218e4c0221d73930709421c700b38e2d01d72820761e436c"
    "20d749c008f2e09320d74ac002f2e09320d71d06c712c2005230b0f2d089d74c"
    "d7393001a4e86c128407bbf2e093d74ac000f2e093ed55e2d20001c000915be0"
    "ebd72c08142091709601d72c081c12e25210b1e30f20d74a111213009601fa40"
    "01fa44f828fa443058baf2e091ed44d0810141d718f405049d7fc8ca00400483"
    "07f453f2e08b8e14038307f45bf2e08c22d70a00216e01b3b0f2d090e2c85003"
    "cf1612f400c9ed54007230d72c08248e2d21f2e092d200ed44d0d2005113baf2"
    "d08f54503091319c01810140d721d70a00f2e08ee2c8ca0058cf16c9ed5493f2"
    "c08de20010935bdb31e1d74cd0b4d6c35e"
)).decode("ascii")
# Public official WalletTg trampoline (not a key):
# https://docs.ton.org/contracts/standard/wallets/telegram/integrate
_TG_CODE = base64.b64encode(bytes.fromhex(
    "b5ee9c7241010101001a000030ff00209821d7498308b9f240df8085f833d0ed1e20"
    "ed53d969427e39"
)).decode("ascii")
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
    layout: str = "v3",
) -> tuple[str, str]:
    code_cells = key_module._boc_cells(code)
    data = _fixed_data(public_key)
    if tg:
        data = _Cell("00000000" + data.bits, ())
    elif layout == "v4":
        data = _Cell(data.bits + "0", ())
    elif layout == "v5":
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
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, endpoint, **kwargs):
            assert kwargs["headers"] == {"Authorization": "Bearer fixture-primary"}
            request = httpx.Request("POST", endpoint)
            return httpx.Response(status, request=request, json=response)

    monkeypatch.setattr(proof_module.httpx, "AsyncClient", FakeClient)
    monkeypatch.setattr(proof_module, "admit_provider_request", AsyncMock())
    observe = AsyncMock()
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
async def test_transport_failure_uses_verified_v3_wallet(
    monkeypatch: pytest.MonkeyPatch, status: int,
) -> None:
    state_init, address = _wallet(_V3_CODE)
    assert key_module._initial_wallet(state_init, address).layout == "v3"
    reader = FakeReader(account={
        "state": "active", "code": _V3_CODE,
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
    observed.assert_awaited_once_with("tonapi", status, None)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", [
    "healthy", "wrong_address", "malformed", "bad_request", "unprocessable",
])
async def test_no_fallback_on_healthy_or_semantic_response(
    monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    state_init, address = _wallet(_V3_CODE)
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
    state_init, address = _wallet(_V3_CODE)
    account = {
        "state": "active", "code": _V3_CODE,
        "data": _fixture_boc([_fixed_data(_KEY)]),
    }
    if kind == "wrong_address":
        address = "0:" + "ff" * 32
    elif kind == "inactive":
        account["state"] = "uninitialized"
    elif kind == "wrong_code":
        account["code"] = _TG_CODE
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
    state_init, address = _wallet(_TG_CODE, tg=True)
    reader = FakeReader(
        account={"state": "active", "code": _TG_CODE},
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


@pytest.mark.parametrize("layout", ["v4", "v5"])
def test_reviewed_fixed_layouts_extract_only_key_and_wallet_id(layout: str):
    bits = _fixed_data(_KEY).bits + "0"
    if layout == "v5":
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
    state_init, address = _wallet(_V3_CODE, public_key=key)
    ts = int(TON_PROOF_NOW.timestamp())
    digest = build_ton_proof_message(
        address=parse_ton_address(address), domain=TON_PROOF_DOMAIN,
        timestamp=ts, payload=TON_PROOF_PAYLOAD,
    )
    reader = FakeReader(account={
        "state": "active", "code": _V3_CODE,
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
async def test_pinned_sdk_wallet_getter_only_exact_read_method():
    raw = {
        "gas_used": 1, "exit_code": 0, "stack": [["num", "0x11"]],
        "block_id": {"workchain": 0, "shard": "8000000000000000",
                     "seqno": 1, "root_hash": "11" * 32, "file_hash": "22" * 32},
        "last_transaction_id": {"lt": "1", "hash": "33" * 32},
    }
    # Real pinned SDK response model, no HTTP request or provider key.
    model = RunGetMethodResult.model_validate(raw)
    getter = AsyncMock(return_value=model)
    reader = ToncenterSdkReader(SimpleNamespace(v2=SimpleNamespace(
        runmethod=SimpleNamespace(run_get_method=getter),
    )))
    address = "0:" + "11" * 32
    body = await reader.wallet_proof_public_key(address, seqno=123)
    assert body["stack"] == raw["stack"]
    assert key_module._getter_key(body) == bytes.fromhex("00" * 31 + "11")
    getter.assert_awaited_once_with(
        address=address, method="get_public_key", stack=[], seqno=123,
    )
    with pytest.raises(ValueError):
        await reader.wallet_proof_public_key(address, seqno=0)
    assert getter.await_count == 1

@pytest.mark.asyncio
async def test_shared_admission_failure_cannot_bypass_provider_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_init, address = _wallet(_V3_CODE)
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
    (_V4_CODE, "v4"), (_V5_CODE, "v5"),
])
async def test_official_v4_v5_code_boc_and_active_wallet(
    monkeypatch: pytest.MonkeyPatch, code: str, layout: str,
):
    state_init, address = _wallet(code, layout=layout)
    initial = key_module._initial_wallet(state_init, address)
    assert initial.layout == layout
    active = _fixed_data(_KEY, seqno=3).bits + "0"
    if layout == "v5":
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
