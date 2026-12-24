"""Bounded read-only reconciliation of a TonConnect signed external command.

The normalized message commitment is only a lookup key. Settlement identity
is the independently qualified EFHC receiving Jetton wallet transaction.
Never broadcast, emulate, or search for payments by amount/time.
"""
from __future__ import annotations

import base64
from decimal import Decimal

from app.core.config_core import get_settings
from app.domain.ton_provider_schedule import ProviderPassBudget
from app.integrations.ton_jetton_body import (
    MAX_BOC_BYTES, _Slice, _body_bytes, _cells, _ordinary_commitment, _ordinary_commitments,
)
from app.integrations.ton_sdk_evidence import (
    _address, _opcode, _successful_jetton_tx, hash_bytes,
    jetton_wallet_observation, masterchain_head_seqno, trace_transactions,
)
from app.integrations.ton_sdk_incoming import open_provider_reader
from app.integrations.ton_sdk_provider_pass import (
    _finality_for_transaction, hydrate_tonapi_jetton_trace, resolve_exact_incoming,
)

_MAX_TRACE_NODES = 64


def _normalized(destination: str, body: tuple[bytes, int]) -> str:
    chain, account = _address(destination).split(":")
    workchain = int(chain)
    if not -128 <= workchain < 128:
        raise ValueError("unsupported external destination")
    bits = ("1000100" + f"{workchain & 255:08b}" + f"{int(account, 16):0256b}"
            + "000001")
    return _ordinary_commitment(bits, (body,))[0].hex()


def external_message_commitment(boc: str, *, sender: str) -> str:
    """TEP-467 normalization; supports bounded standard external-in BOC."""
    if not isinstance(boc, str) or len(boc) > 4 * ((MAX_BOC_BYTES + 2) // 3):
        raise ValueError("invalid external message BOC")
    raw = base64.b64decode(boc, validate=True)
    if base64.b64encode(raw).decode("ascii") != boc:
        raise ValueError("invalid external message encoding")
    cells = _cells(raw)
    part = _Slice(cells)
    if part.uint(2) != 2 or part.uint(2) != 0:
        raise ValueError("expected external-in with absent source")
    destination = part.address()
    if destination != _address(sender):
        raise ValueError("external message destination mismatch")
    part.coins()
    if part.uint(1):
        # A referenced StateInit can be skipped by normalization; do not
        # guess boundaries for an inline StateInit.
        if part.uint(1) != 1 or not part.refs:
            raise ValueError("unsupported inline StateInit")
        part.refs.pop(0)
    commitments = _ordinary_commitments(cells)
    if part.uint(1):
        if part.bits or len(part.refs) != 1:
            raise ValueError("invalid external referenced body")
        body = commitments[part.refs[0]]
    else:
        body = _ordinary_commitment(part.bits, tuple(commitments[r] for r in part.refs))
    return _normalized(destination, body)


def _external_identity(provider: str, tx: dict, *, sender: str, message_hash: str) -> bytes:
    if _address(tx.get("account")) != sender:
        raise ValueError("message lookup returned another wallet")
    message = tx.get("in_msg")
    if not isinstance(message, dict) or message.get("source") is not None:
        raise ValueError("missing external inbound message")
    if _address(message.get("destination")) != sender:
        raise ValueError("external inbound destination mismatch")
    if provider == "tonapi":
        if message.get("msg_type") != "ext_in_msg":
            raise ValueError("not an external-in transaction")
    elif provider == "toncenter":
        if hash_bytes(message.get("hash_norm")) != hash_bytes(message_hash):
            raise ValueError("normalized message identity mismatch")
    else:
        raise ValueError("unsupported provider")
    body = _ordinary_commitments(_cells(_body_bytes(provider, message)))[0]
    if _normalized(sender, body) != message_hash:
        raise ValueError("normalized external body mismatch")
    _successful_jetton_tx(provider, tx)
    return hash_bytes(tx.get("hash"))


def _linked(provider: str, parent: dict, child: dict, *, source: str, destination: str, opcode: int) -> bool:
    """A unique precise message edge, not just membership of the same trace."""
    inbound = child.get("in_msg")
    if not isinstance(inbound, dict) or _address(child.get("account")) != destination:
        return False
    if inbound.get("source") is None or _address(inbound["source"]) != source:
        return False
    if (_address(inbound.get("destination")) != destination
            or inbound.get("bounced") is not False or _opcode(provider, inbound) != opcode):
        return False
    outgoing = parent.get("out_msgs")
    if not isinstance(outgoing, list):
        raise ValueError("missing outgoing message evidence")
    matches = [m for m in outgoing if isinstance(m, dict)
               and hash_bytes(m.get("hash")) == hash_bytes(inbound.get("hash"))]
    if len(matches) != 1:
        return False
    msg = matches[0]
    if (_address(msg.get("source")) != source or _address(msg.get("destination")) != destination
            or msg.get("bounced") is not False or _opcode(provider, msg) != opcode):
        raise ValueError("message edge identity mismatch")
    return True


async def resolve_external_payout_receiver(
    *, message_hash: str, sender: str, recipient: str, amount_atomic: Decimal,
) -> str | None:
    """Resolve only a complete, unique path from the reserved wallet command."""
    message_hash = hash_bytes(message_hash).hex()
    sender, recipient = _address(sender), _address(recipient)
    settings = get_settings()
    master = _address(settings.EFHC_JETTON_MASTER_ADDRESS)
    budget = ProviderPassBudget.start()

    async def resolve(provider):
        async with open_provider_reader(provider, budget=budget) as reader:
            async def admitted(call, *args, **kwargs):
                budget.require_admission()
                return await call(*args, **kwargs)

            try:
                lookup = await admitted(reader.transaction_by_external_message, message_hash)
            except Exception as exc:
                if getattr(exc, "status", None) == 404 or getattr(exc, "status_code", None) == 404:
                    return None
                raise
            if provider == "toncenter":
                rows = lookup.get("transactions")
                if rows == []:
                    return None
                if not isinstance(rows, list) or len(rows) != 1:
                    raise ValueError("ambiguous external message lookup")
                lookup = rows[0]
            root_id = _external_identity(provider, lookup, sender=sender, message_hash=message_hash)
            exact = await admitted(reader.exact_transaction, root_id.hex())
            if provider == "toncenter":
                rows = exact.get("transactions")
                if not isinstance(rows, list) or len(rows) != 1:
                    raise ValueError("ambiguous exact external transaction")
                exact = rows[0]
            if _external_identity(provider, exact, sender=sender, message_hash=message_hash) != root_id:
                raise ValueError("external lookup/exact conflict")
            trace = await admitted(reader.trace_by_transaction, root_id.hex())
            found = trace_transactions(provider, trace, max_nodes=_MAX_TRACE_NODES)
            if root_id not in found or hash_bytes(found[root_id]["in_msg"]["hash"]) != hash_bytes(exact["in_msg"]["hash"]):
                raise ValueError("external root/trace mismatch")
            sender_wallet = jetton_wallet_observation(provider,
                await admitted(reader.jetton_wallet, sender, master), owner=sender, master=master)
            receiver_wallet = jetton_wallet_observation(provider,
                await admitted(reader.jetton_wallet, recipient, master), owner=recipient, master=master)
            if sender_wallet == receiver_wallet:
                raise ValueError("self-payout is not qualified")
            if provider == "tonapi":
                trace = await hydrate_tonapi_jetton_trace(admitted, reader, trace,
                    wallets={sender_wallet, receiver_wallet})
                found = trace_transactions(provider, trace, max_nodes=_MAX_TRACE_NODES)
            candidates = []
            for tx_id, tx in found.items():
                if _address(tx.get("account")) != sender_wallet:
                    continue
                if not _linked(provider, exact, tx, source=sender,
                               destination=sender_wallet, opcode=0x0f8a7ea5):
                    continue
                _successful_jetton_tx(provider, tx)
                for recv_id, recv in found.items():
                    if _linked(provider, tx, recv, source=sender_wallet,
                               destination=receiver_wallet, opcode=0x178d4519):
                        candidates.append(recv_id.hex())
            if len(candidates) != 1:
                return None
            receipt = candidates[0]
            event = await resolve_exact_incoming(reader, provider=provider,
                network=settings.TON_NETWORK, wallet=recipient, masters={"EFHC": master},
                tx_hash=receipt, budget=budget, jetton_only=True)
            if (event is None or _address(event.from_address) != sender
                    or event.amount_asset != amount_atomic):
                raise ValueError("external payout receipt does not match reservation")
            tip = await admitted(reader.masterchain_head)
            await _finality_for_transaction(admitted, reader, provider, settings.TON_NETWORK,
                masterchain_head_seqno(provider, tip, network=settings.TON_NETWORK), exact, root_id.hex())
            return receipt

    # TonAPI explicitly documents normalized lookup; Ton Center's exact
    # endpoint may return no normalized results. Never infer a match on a miss.
    first = await resolve("tonapi")
    if first is not None:
        return first
    return await resolve("toncenter")
