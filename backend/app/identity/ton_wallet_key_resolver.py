"""Provider-neutral TON Proof key resolution; no account or session writes.

TONAPI remains the primary. Only its transport/access failure permits the
separately admitted TON Center read of an independently derived wallet.
"""
from __future__ import annotations

import asyncio
import base64
import re
from dataclasses import dataclass
from typing import Any

from app.core.ton_provider_credentials import resolve_ton_provider_key
from app.identity.ton_proof_verification import (
    TON_PROOF_STATE_INIT_MAX_BYTES,
    TonApiStateInitResolver,
    TonNetwork,
    TonProofVerificationError,
    TonWalletKeyMaterial,
    TonWalletKeyResolver,
    canonicalize_configured_ton_network,
    validate_ton_state_init,
)
from app.integrations.ton_jetton_body import (
    _Cell,
    _ordinary_commitments,
    _read_boc,
    _Slice,
)
from app.integrations.ton_sdk_evidence import masterchain_head_seqno
from app.integrations.ton_sdk_transport import open_toncenter_reader
from app.lib.ton_address import parse_ton_address

# Official code hashes and data layouts:
# https://docs.ton.org/contracts/standard/wallets/history
# https://docs.ton.org/contracts/standard/wallets/telegram/integrate
_REVIEWED_CODES = {
    "b61041a58a7980b946e8fb9e198e3c904d24799ffa36574ea4251c41a566f581": "fixed_subwallet",
    "84dafa449f98a6987789ba232358072bc0f76dc4524002a5d0918b9a75d2d599": "fixed_subwallet",
    "64dd54805522c5be8a9db59cea0105ccf0d08786ca79beb8cb79e880a8d7322d": "fixed_plugins",
    "feb5ff6820e2ff0d9483e7e0d62c817d846789fb4ae580c878866d959dabd5c0": "fixed_plugins",
    "20834b7b72b112147e1b2fb457b84e74d1a30f04f737d4f62a668e9552d2b72f": "fixed_extensions",
    "9149ae51c1e4689710cebf7830297b16acfbadb363a920a537893e7ffeeca768": "rotating",
}
_MAX_CELLS = 1024


@dataclass(frozen=True, slots=True, repr=False)
class _WalletState:
    code_hash: bytes
    layout: str
    wallet_id: int
    public_key: bytes


def _boc_cells(value: object) -> list[_Cell]:
    encoded = validate_ton_state_init(value)
    raw = base64.b64decode(
        encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True,
    )
    cells, _ = _read_boc(
        raw, max_bytes=TON_PROOF_STATE_INIT_MAX_BYTES,
        max_cells=_MAX_CELLS,
    )
    return cells


def _fixed_key(
    cells: list[_Cell], index: int, layout: str,
) -> tuple[int, bytes]:
    view = _Slice(cells, index)
    if layout == "fixed_extensions":
        view.uint(1)  # is_signature_allowed
    view.uint(32)  # seqno
    wallet_id = view.uint(32)
    key = view.uint(256).to_bytes(32, "big")
    if layout in {"fixed_plugins", "fixed_extensions"}:
        dictionary = view.uint(1)
    else:
        dictionary = 0
    if view.bits or len(view.refs) != dictionary:
        raise ValueError("unsupported wallet data layout")
    return wallet_id, key


def _initial_wallet(state_init: str, address: str) -> _WalletState:
    try:
        cells = _boc_cells(state_init)
        root = cells[0]
        # Ordinary StateInit: no split depth/special/library; exactly code
        # and data. No address supplied by a provider is trusted here.
        if root.bits != "00110" or len(root.refs) != 2:
            raise ValueError("unsupported StateInit layout")
        commitments = _ordinary_commitments(cells)
        if commitments[0][0] != parse_ton_address(address).account_id:
            raise TonProofVerificationError("STATE_INIT_ADDRESS_MISMATCH")
        code_index, data_index = root.refs
        code_hash = commitments[code_index][0]
        layout = _REVIEWED_CODES.get(code_hash.hex())
        if layout is None:
            raise TonProofVerificationError("STATE_INIT_WALLET_UNSUPPORTED")
        if layout == "rotating":
            view = _Slice(cells, data_index)
            if view.uint(8) != 0 or view.uint(32) != 0:
                raise ValueError("unsupported WalletTg initial revision")
            wallet_id = view.uint(32)
            # Original anchor, NEVER the signing key after rotation.
            key = view.uint(256).to_bytes(32, "big")
            if view.bits or view.refs:
                raise ValueError("unsupported WalletTg data")
        else:
            wallet_id, key = _fixed_key(cells, data_index, layout)
        return _WalletState(code_hash, layout, wallet_id, key)
    except TonProofVerificationError:
        raise
    except ValueError as exc:
        raise TonProofVerificationError(
            "STATE_INIT_RESOLUTION_INVALID",
        ) from exc


def _active_wallet_code(
    account: dict[str, Any], wallet: _WalletState,
) -> None:
    if account.get("state") != "active" or account.get("suspended") is True:
        raise TonProofVerificationError("STATE_INIT_ACCOUNT_INACTIVE")
    code_cells = _boc_cells(account.get("code"))
    code = _ordinary_commitments(code_cells)[0][0]
    if code != wallet.code_hash:
        raise TonProofVerificationError("STATE_INIT_CODE_MISMATCH")


def _fixed_active_key(
    account: dict[str, Any], wallet: _WalletState,
) -> bytes:
    cells = _boc_cells(account.get("data"))
    _ordinary_commitments(cells)
    wallet_id, key = _fixed_key(cells, 0, wallet.layout)
    if wallet_id != wallet.wallet_id or key != wallet.public_key:
        raise TonProofVerificationError(
            "STATE_INIT_PUBLIC_KEY_MISMATCH",
        )
    return key


def _getter_key(result: dict[str, Any]) -> bytes:
    # A WalletTg current-key get method is accepted only after code and
    # original address have been checked at the same masterchain seqno.
    stack = result.get("stack")
    if (
        type(result.get("exit_code")) is not int
        or result["exit_code"] != 0
        or not isinstance(stack, list)
        or len(stack) != 1
        or not isinstance(stack[0], (list, tuple))
        or len(stack[0]) != 2
        or stack[0][0] != "num"
    ):
        raise ValueError("invalid WalletTg getter")
    value = stack[0][1]
    if type(value) is int:
        number = value
    elif isinstance(value, str) and re.fullmatch(
        r"(?:0x[0-9a-fA-F]{1,64}|0|[1-9][0-9]{0,77})", value,
    ):
        number = int(value, 16 if value.startswith("0x") else 10)
    else:
        raise ValueError("invalid WalletTg getter key")
    if not 0 <= number < 2**256:
        raise ValueError("invalid WalletTg getter key range")
    return number.to_bytes(32, "big")


class TonCenterWalletKeyResolver:
    """Independent initial state validation; active, reviewed wallet only."""

    def __init__(self, *, configured_network: str, timeout: float = 10.0):
        self._network = canonicalize_configured_ton_network(
            configured_network,
        )
        self._timeout = timeout

    async def resolve(
        self, *, state_init: str, address: str, network: TonNetwork,
    ) -> TonWalletKeyMaterial:
        if network != self._network:
            raise TonProofVerificationError("NETWORK_MISMATCH")
        wallet = _initial_wallet(state_init, address)
        try:
            async with asyncio.timeout(self._timeout):
                async with open_toncenter_reader(
                    network=network,
                    api_key=await resolve_ton_provider_key("toncenter"),
                    timeout=self._timeout,
                    interactive=True,
                ) as reader:
                    seqno = masterchain_head_seqno(
                        "toncenter", await reader.masterchain_head(),
                        network=network,
                    )
                    account = await reader.historical_account_state(
                        address, seqno=seqno,
                    )
                    _active_wallet_code(account, wallet)
                    if wallet.layout == "rotating":
                        key = _getter_key(
                            await reader.wallet_proof_public_key(
                                address, seqno=seqno,
                            )
                        )
                    else:
                        key = _fixed_active_key(account, wallet)
        except TonProofVerificationError:
            raise
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            raise TonProofVerificationError(
                "STATE_INIT_RESOLUTION_INVALID",
            ) from exc
        except Exception as exc:
            # SDK transport/admission errors must fail closed without
            # exposing provider exceptions or performing another retry.
            raise TonProofVerificationError(
                "STATE_INIT_RESOLUTION_FAILED",
            ) from exc
        return TonWalletKeyMaterial(
            address=address, public_key=key, network=network,
            source="toncenter_wallet_state",
        )


class FailoverWalletKeyResolver:
    """Fallback exactly once, and never on proof or wallet mismatch."""

    def __init__(
        self, *, primary: TonWalletKeyResolver, fallback: TonWalletKeyResolver,
    ) -> None:
        self._primary = primary
        self._fallback = fallback

    async def resolve(
        self, *, state_init: str, address: str, network: TonNetwork,
    ) -> TonWalletKeyMaterial:
        try:
            return await self._primary.resolve(
                state_init=state_init, address=address, network=network,
            )
        except TonProofVerificationError as exc:
            if exc.reason != "STATE_INIT_RESOLUTION_FAILED":
                raise
        return await self._fallback.resolve(
            state_init=state_init, address=address, network=network,
        )


def create_wallet_key_resolver(
    *, base_url: str, api_key: str, configured_network: str,
) -> TonWalletKeyResolver:
    return FailoverWalletKeyResolver(
        primary=TonApiStateInitResolver(
            base_url=base_url, api_key=api_key,
            configured_network=configured_network,
        ),
        fallback=TonCenterWalletKeyResolver(
            configured_network=configured_network,
        ),
    )
