(
    'Bounded read-only reconciliation of a TonConnect signed external '
    'command.\n\nThe normalized message commitment is only a lookup '
    'key. Settlement identity\nis the independently qualified EFHC '
    'receiving Jetton wallet transaction.\nNever broadcast, emulate, '
    'or search for payments by amount/time.\n'
)

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from decimal import Decimal
from time import monotonic
from typing import Any

from app.core.config_core import get_settings
from app.core.logging_core import get_logger
from app.domain.ton_provider_schedule import (
    Provider,
    ProviderPassBudget,
    RequestAdmissionClosed,
)
from app.integrations.ton_jetton_body import (
    MAX_BOC_BYTES,
    _body_bytes,
    _cells,
    _ordinary_commitment,
    _ordinary_commitments,
    _Slice,
    decode_jetton_body,
)
from app.integrations.ton_sdk_evidence import (
    _address,
    _opcode,
    _successful_jetton_tx,
    hash_bytes,
    jetton_wallet_observation,
    masterchain_head_seqno,
    toncenter_finality_observation,
    trace_transactions,
)
from app.integrations.ton_sdk_incoming import open_provider_reader
from app.integrations.ton_sdk_provider_pass import (
    _finality_for_transaction,
    hydrate_tonapi_jetton_trace,
    resolve_exact_incoming,
)

_MAX_TRACE_NODES = 64
logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class PayoutReadBudget(ProviderPassBudget):
    (
        'Serial scheduler work ceiling; includes provider HTTP trace '
        'admission.'
    )

    deadline_sec: float = 180.0
    admission_limit: int = 192
    _admissions: list[int] = field(
        default_factory=lambda: [0], compare=False
    )

    @property
    def admission_open(self) -> bool:
        return (
            self.elapsed < self.deadline_sec
            and self._admissions[0] < self.admission_limit
        )

    def require_admission(self) -> None:
        if not self.admission_open:
            raise RequestAdmissionClosed("payout read budget exhausted")
        self._admissions[0] += 1

    def for_claim(self, timeout: float) -> PayoutReadBudget:
        # Keep a full existing 20-second SDK request plus commit margin
        # before
        # the scheduler cancels the claim; share the same hard admission
        # count.
        return PayoutReadBudget(
            monotonic(),
            deadline_sec=max(0.0, timeout - 22.0),
            admission_limit=self.admission_limit,
            _admissions=self._admissions,
        )


def _normalized(destination: str, body: tuple[bytes, int]) -> str:
    chain, account = _address(destination).split(":")
    workchain = int(chain)
    if not -128 <= workchain < 128:
        raise ValueError("unsupported external destination")
    bits = (
        "1000100"
        + f"{workchain & 255:08b}"
        + f"{int(account, 16):0256b}"
        + "000001"
    )
    return _ordinary_commitment(bits, (body,))[0].hex()


def external_message_commitment(boc: str, *, sender: str) -> str:
    (
        'TEP-467 normalization; supports bounded standard external-in '
        'BOC.'
    )
    if not isinstance(boc, str) or len(boc) > 4 * (
        (MAX_BOC_BYTES + 2) // 3
    ):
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
        body = _ordinary_commitment(
            part.bits, tuple(commitments[r] for r in part.refs)
        )
    return _normalized(destination, body)


def _external_identity(
    provider: str, tx: dict, *, sender: str, message_hash: str
) -> bytes:
    if _address(tx.get("account")) != sender:
        raise ValueError("message lookup returned another wallet")
    message = tx.get("in_msg")
    if (
        not isinstance(message, dict)
        or message.get("source") is not None
    ):
        raise ValueError("missing external inbound message")
    if _address(message.get("destination")) != sender:
        raise ValueError("external inbound destination mismatch")
    if provider == "tonapi":
        if message.get("msg_type") != "ext_in_msg":
            raise ValueError("not an external-in transaction")
    elif provider == "toncenter":
        if hash_bytes(message.get("hash_norm")) != hash_bytes(
            message_hash
        ):
            raise ValueError("normalized message identity mismatch")
    else:
        raise ValueError("unsupported provider")
    body = _ordinary_commitments(
        _cells(_body_bytes(provider, message))
    )[0]
    if _normalized(sender, body) != message_hash:
        raise ValueError("normalized external body mismatch")
    _successful_jetton_tx(provider, tx)
    return hash_bytes(tx.get("hash"))


def _linked(
    provider: str,
    parent: dict,
    child: dict,
    *,
    source: str,
    destination: str,
    opcode: int,
) -> bool:
    (
        'A unique precise message edge, not just membership of the '
        'same trace.'
    )
    inbound = child.get("in_msg")
    if (
        not isinstance(inbound, dict)
        or _address(child.get("account")) != destination
    ):
        return False
    if (
        inbound.get("source") is None
        or _address(inbound["source"]) != source
    ):
        return False
    if (
        _address(inbound.get("destination")) != destination
        or inbound.get("bounced") is not False
        or _opcode(provider, inbound) != opcode
    ):
        return False
    outgoing = parent.get("out_msgs")
    if not isinstance(outgoing, list):
        raise ValueError("missing outgoing message evidence")
    matches = [
        m
        for m in outgoing
        if isinstance(m, dict)
        and hash_bytes(m.get("hash")) == hash_bytes(inbound.get("hash"))
    ]
    if len(matches) != 1:
        return False
    msg = matches[0]
    if (
        _address(msg.get("source")) != source
        or _address(msg.get("destination")) != destination
        or msg.get("bounced") is not False
        or _opcode(provider, msg) != opcode
    ):
        raise ValueError("message edge identity mismatch")
    return True


async def resolve_external_payout_receiver(
    *,
    message_hash: str,
    sender: str,
    recipient: str,
    amount_atomic: Decimal,
    query_id: int | None = None,
    budget: ProviderPassBudget | None = None,
    provider_only: Provider | None = None,
) -> str | None:
    (
        'Resolve only a complete, unique path from the reserved wallet '
        'command.'
    )
    message_hash = hash_bytes(message_hash).hex()
    sender, recipient = _address(sender), _address(recipient)
    settings = get_settings()
    master = _address(settings.EFHC_JETTON_MASTER_ADDRESS)
    budget = budget or ProviderPassBudget.start()

    async def resolve(provider) -> str | None:
        async with open_provider_reader(
            provider, budget=budget
        ) as reader:

            async def admitted(call, *args, **kwargs):
                budget.require_admission()
                return await call(*args, **kwargs)

            try:
                lookup = await admitted(
                    reader.transaction_by_external_message, message_hash
                )
            except Exception as exc:
                if (
                    getattr(exc, "status", None) == 404
                    or getattr(exc, "status_code", None) == 404
                ):
                    return None
                raise
            if provider == "toncenter":
                rows = lookup.get("transactions")
                if rows == []:
                    return None
                if not isinstance(rows, list) or len(rows) != 1:
                    raise ValueError(
                        "ambiguous external message lookup"
                    )
                lookup = rows[0]
            root_id = _external_identity(
                provider,
                lookup,
                sender=sender,
                message_hash=message_hash,
            )
            exact = await admitted(
                reader.exact_transaction, root_id.hex()
            )
            if provider == "toncenter":
                rows = exact.get("transactions")
                if not isinstance(rows, list) or len(rows) != 1:
                    raise ValueError(
                        "ambiguous exact external transaction"
                    )
                exact = rows[0]
            if (
                _external_identity(
                    provider,
                    exact,
                    sender=sender,
                    message_hash=message_hash,
                )
                != root_id
            ):
                raise ValueError("external lookup/exact conflict")
            trace = await admitted(
                reader.trace_by_transaction, root_id.hex()
            )
            found = trace_transactions(
                provider, trace, max_nodes=_MAX_TRACE_NODES
            )
            if root_id not in found or hash_bytes(
                found[root_id]["in_msg"]["hash"]
            ) != hash_bytes(exact["in_msg"]["hash"]):
                raise ValueError("external root/trace mismatch")
            sender_wallet = jetton_wallet_observation(
                provider,
                await admitted(reader.jetton_wallet, sender, master),
                owner=sender,
                master=master,
            )
            receiver_wallet = jetton_wallet_observation(
                provider,
                await admitted(reader.jetton_wallet, recipient, master),
                owner=recipient,
                master=master,
            )
            if sender_wallet == receiver_wallet:
                raise ValueError("self-payout is not qualified")
            if provider == "tonapi":
                trace = await hydrate_tonapi_jetton_trace(
                    admitted,
                    reader,
                    trace,
                    wallets={sender_wallet, receiver_wallet},
                )
                found = trace_transactions(
                    provider, trace, max_nodes=_MAX_TRACE_NODES
                )
            candidates = []
            for _tx_id, tx in found.items():
                if _address(tx.get("account")) != sender_wallet:
                    continue
                if not _linked(
                    provider,
                    exact,
                    tx,
                    source=sender,
                    destination=sender_wallet,
                    opcode=0x0F8A7EA5,
                ):
                    continue
                if query_id is not None:
                    command = _Slice(
                        _cells(_body_bytes(provider, tx["in_msg"]))
                    )
                    if (
                        command.uint(32) != 0x0F8A7EA5
                        or command.uint(64) != query_id
                        or command.coins() != amount_atomic
                        or command.address() != recipient
                    ):
                        continue
                _successful_jetton_tx(provider, tx)
                for recv_id, recv in found.items():
                    if _linked(
                        provider,
                        tx,
                        recv,
                        source=sender_wallet,
                        destination=receiver_wallet,
                        opcode=0x178D4519,
                    ):
                        if query_id is not None:
                            body = decode_jetton_body(
                                provider,
                                recv["in_msg"],
                                opcode=0x178D4519,
                            )
                            if (
                                body.query_id != query_id
                                or body.atomic != amount_atomic
                                or body.sender != sender
                            ):
                                continue
                        candidates.append(recv_id.hex())
            if len(candidates) != 1:
                return None
            receipt = candidates[0]
            event = await resolve_exact_incoming(
                reader,
                provider=provider,
                network=settings.TON_NETWORK,
                wallet=recipient,
                masters={"EFHC": master},
                tx_hash=receipt,
                budget=budget,
                jetton_only=True,
            )
            if (
                event is None
                or _address(event.from_address) != sender
                or event.amount_asset != amount_atomic
            ):
                raise ValueError(
                    "external payout receipt does not match reservation"
                )
            tip = await admitted(reader.masterchain_head)
            await _finality_for_transaction(
                admitted,
                reader,
                provider,
                settings.TON_NETWORK,
                masterchain_head_seqno(
                    provider, tip, network=settings.TON_NETWORK
                ),
                exact,
                root_id.hex(),
            )
            return receipt

    if provider_only is not None:
        if provider_only not in ("tonapi", "toncenter"):
            raise ValueError("unsupported provider")
        return await resolve(provider_only)

    # TonAPI explicitly documents normalized lookup; Ton Center's exact
    # endpoint may return no normalized results. Never infer a match on
    # a miss.
    first_error: Exception | None = None
    try:
        first = await resolve("tonapi")
        if first is not None:
            return first
    except Exception as exc:
        first_error = exc
    second = await resolve("toncenter")
    if second is None and first_error is not None:
        raise first_error
    return second


def _candidate_commitments(
    row: dict,
    *,
    sender: str,
    recipient: str,
    amount_atomic: Decimal,
    query_id: int,
) -> set[str]:
    (
        'Read exact TEP-74 commands, never infer candidates from '
        'amount/time.'
    )
    inbound = row.get("in_msg")
    if (
        not isinstance(inbound, dict)
        or inbound.get("source") is not None
    ):
        return set()
    outgoing = row.get("out_msgs")
    if not isinstance(outgoing, list):
        raise ValueError("missing outbound account evidence")
    found: set[str] = set()
    for msg in outgoing:
        if not isinstance(msg, dict):
            raise ValueError("invalid outbound account evidence")
        if msg.get("destination") is None:
            continue  # external-out cannot invoke a Jetton wallet
        opcode = msg.get("opcode")
        if (
            opcode is not None
            and _opcode("toncenter", msg) != 0x0F8A7EA5
        ):
            continue
        command = _Slice(_cells(_body_bytes("toncenter", msg)))
        if len(command.bits) < 32 or command.uint(32) != 0x0F8A7EA5:
            if opcode is not None:
                raise ValueError("outbound command opcode mismatch")
            continue
        if (
            command.uint(64) != query_id
            or command.coins() != amount_atomic
            or command.address() != recipient
        ):
            continue
        if _address(msg.get("source")) != sender:
            raise ValueError("outbound command sender mismatch")
        body = _ordinary_commitments(
            _cells(_body_bytes("toncenter", inbound))
        )[0]
        found.add(_normalized(sender, body))
    return found


async def _scan_recipient_payout_receipts(
    *,
    sender: str,
    recipient: str,
    amount_atomic: Decimal,
    query_id: int | None,
    issued_at: int,
    now: int,
    budget: ProviderPassBudget,
) -> tuple[set[str], bool]:
    (
        'Only finalized matching receiver executions; indexed pages '
        'are not absence proof.'
    )
    from app.integrations.ton_sdk_pagination import unsigned_int

    sender, recipient = _address(sender), _address(recipient)
    same_owner = sender == recipient
    # Modern settlement never accepts self-payout; only legacy read-only
    # review can scan it.
    if same_owner and query_id is not None:
        raise ValueError("self-payout")
    master = _address(get_settings().EFHC_JETTON_MASTER_ADDRESS)
    async with open_provider_reader(
        "toncenter", budget=budget
    ) as reader:

        async def admitted(call, *args, **kwargs):
            budget.require_admission()
            return await call(*args, **kwargs)

        receiver_wallet = jetton_wallet_observation(
            "toncenter",
            await admitted(reader.jetton_wallet, recipient, master),
            owner=recipient,
            master=master,
        )
        sender_wallet = (
            receiver_wallet
            if same_owner
            else jetton_wallet_observation(
                "toncenter",
                await admitted(reader.jetton_wallet, sender, master),
                owner=sender,
                master=master,
            )
        )
        if receiver_wallet == sender_wallet and not same_owner:
            raise ValueError("self-payout")
        matches: set[str] = set()
        # One full provider page replaces four small requests;
        # no wait for a full page, and saturation is not completeness.
        page = await admitted(
            reader.native_page,
            receiver_wallet,
            limit=1000,
            offset=0,
            start_utime=max(1, issued_at - 30),
            end_utime=now,
        )
        rows = page.get("transactions")
        if not isinstance(rows, list) or len(rows) > 1000:
            raise ValueError("invalid receiver transactions")
        for row in rows:
            if _address(row.get("account")) != receiver_wallet:
                raise ValueError("receiver account mismatch")
            inbound = row.get("in_msg")
            if (
                not isinstance(inbound, dict)
                or inbound.get("source") is None
                or _address(inbound["source"]) != sender_wallet
                or inbound.get("opcode") is None
                or _opcode("toncenter", inbound) != 0x178D4519
            ):
                continue
            body = decode_jetton_body(
                "toncenter", inbound, opcode=0x178D4519
            )
            if (
                (query_id is not None and body.query_id != query_id)
                or body.atomic != amount_atomic
                or body.sender != sender
            ):
                continue
            if (
                _address(inbound.get("destination"))
                != receiver_wallet
                or inbound.get("bounced") is not False
                or not issued_at - 30
                <= unsigned_int(row.get("now"))
                <= now
            ):
                raise ValueError("receiver message mismatch")
            receipt = hash_bytes(row.get("hash")).hex()
            toncenter_finality_observation(
                {"transactions": [row]}, receipt
            )
            # Provider reports whether the actual recipient
            # transaction
            # executed, rather than the success of the sender
            # command.
            description = row.get("description")
            if (
                not isinstance(description, dict)
                or description.get("aborted") is not False
            ):
                raise ValueError("receiver transaction aborted")
            compute, action = (
                description.get("compute_ph"),
                description.get("action"),
            )
            if (
                not isinstance(compute, dict)
                or compute.get("success") is not True
                or compute.get("skipped") is not False
                or (
                    action is not None
                    and (
                        not isinstance(action, dict)
                        or action.get("success") is not True
                    )
                )
            ):
                raise ValueError(
                    "receiver execution not successful"
                )
            matches.add(receipt)
        complete_page_window = len(rows) < 1000
        return matches, complete_page_window


async def resolve_reserved_payout_receiver_direct(
    *,
    sender: str,
    recipient: str,
    amount_atomic: Decimal,
    query_id: int,
    issued_at: int,
    now: int,
    budget: ProviderPassBudget,
) -> str | None:
    (
        'Positive settlement still requires the exact immutable modern '
        'nonce.'
    )
    if not 0 < query_id < 2**64:
        raise ValueError("invalid payout nonce")
    matches, _ = await _scan_recipient_payout_receipts(
        sender=sender,
        recipient=recipient,
        amount_atomic=amount_atomic,
        query_id=query_id,
        issued_at=issued_at,
        now=now,
        budget=budget,
    )
    if len(matches) > 1:
        raise ValueError("ambiguous recipient receipt")
    return next(iter(matches), None)


async def observe_legacy_payout_receiver(
    *,
    sender: str,
    recipient: str,
    amount_atomic: Decimal,
    issued_at: int,
    now: int,
    budget: ProviderPassBudget | None = None,
) -> dict:
    (
        'Read-only OWNER review for pre-nonce reservations. Never '
        'release or settle a claim.'
    )
    matches, complete = await _scan_recipient_payout_receipts(
        sender=sender,
        recipient=recipient,
        amount_atomic=amount_atomic,
        query_id=None,
        issued_at=issued_at,
        now=now,
        budget=budget or ProviderPassBudget.start(),
    )
    return {
        "candidate_count": len(matches),
        "candidate_hashes": sorted(matches)[:4],
        "indexed_window_complete": complete,
        "absence_proven": False,
        "self_payout": _address(sender) == _address(recipient),
    }


async def discover_reserved_payout_receiver(
    *,
    sender: str,
    recipient: str,
    amount_atomic: Decimal,
    query_id: int,
    issued_at: int,
    valid_until: int,
    now: int,
    progress: dict | None = None,
    budget: ProviderPassBudget | None = None,
) -> tuple[dict, tuple[str, str | None] | None]:
    (
        'Bounded positive tracking with a verified predecessor '
        'checkpoint.\n\n    The current EFHC provider-trust model '
        'attests historical account state at\n    a pinned masterchain '
        'identity; it is NOT a locally verified Merkle proof.\n    '
        'Each traversed tx is qualified by exact account/hash/LT and '
        'finalized\n    membership. Only a continuous predecessor path '
        'can advance the cursor.\n    This is a discovery checkpoint, '
        'never proof that no transfer occurred.\n    '
    )
    from app.integrations.ton_sdk_evidence import account_predecessor
    from app.integrations.ton_sdk_pagination import unsigned_int
    from app.integrations.ton_sdk_provider_pass import (
        _pinned_masterchain_matches,
    )

    sender, recipient = _address(sender), _address(recipient)
    if (
        not 0 < query_id < 2**64
        or not 0 < issued_at <= now
        or valid_until <= issued_at
        or sender == recipient
    ):
        raise ValueError("invalid payout search authority")
    settings = get_settings()
    budget = budget or ProviderPassBudget.start()
    state = dict(
        progress
        or {
            "covered": None,
            "anchor": None,
            "cursor": None,
            "candidates": [],
        }
    )
    if set(state) != {"covered", "anchor", "cursor", "candidates"}:
        raise ValueError("invalid payout progress schema")
    candidates = set(state["candidates"])
    if len(candidates) > 4 or any(
        hash_bytes(h).hex() != h for h in candidates
    ):
        raise ValueError("invalid payout progress candidates")
    try:
        receipt = await resolve_reserved_payout_receiver_direct(
            sender=sender,
            recipient=recipient,
            amount_atomic=amount_atomic,
            query_id=query_id,
            issued_at=issued_at,
            now=now,
            budget=budget,
        )
        if receipt is not None:
            return state, (receipt, None)
    except Exception as exc:
        # A provider failure is never evidence of absence. Continue only
        # the
        # existing sender coverage path, preserving any discovered
        # command.
        logger.warning(
            "direct payout receipt unavailable (%s): %s",
            type(exc).__name__,
            str(exc)[:120]
            if isinstance(exc, ValueError)
            else "provider error",
        )

    covered, anchor, cursor = (
        state["covered"],
        state["anchor"],
        state["cursor"],
    )
    if covered is not None and (
        len(covered) != 6
        or hash_bytes(covered[0]).hex() != covered[0]
        or not 0 < int(covered[1]) < 2**64
        or int(covered[2]) <= 0
        or hash_bytes(covered[3]).hex() != covered[3]
        or hash_bytes(covered[4]).hex() != covered[4]
        or int(covered[5]) <= 0
    ):
        raise ValueError("invalid payout covered identity")

    try:
        async with open_provider_reader(
            "toncenter", budget=budget
        ) as reader:

            async def admitted(call, *args, **kwargs):
                budget.require_admission()
                return await call(*args, **kwargs)

            block_evidence: dict[tuple[str, ...], Any] = {}
            if progress is None:
                # Fast positive candidate only; indexed history does not
                # advance
                # the durable predecessor cursor or establish absence.
                try:
                    index_page = await admitted(
                        reader.native_page,
                        sender,
                        limit=1000,
                        offset=0,
                        start_utime=max(1, issued_at - 30),
                        end_utime=now,
                    )
                    index_rows = index_page.get("transactions")
                    if isinstance(index_rows, list):
                        for row in index_rows:
                            if _address(row.get("account")) != sender:
                                raise ValueError(
                                    
                                        'payout indexed candidate '
                                        'scope mismatch'
                                    
                                )
                            candidates.update(
                                _candidate_commitments(
                                    row,
                                    sender=sender,
                                    recipient=recipient,
                                    amount_atomic=amount_atomic,
                                    query_id=query_id,
                                )
                            )
                            if len(candidates) > 4:
                                raise ValueError(
                                    "ambiguous payout command history"
                                )
                except (TypeError, ValueError, KeyError):
                    pass  # indexed lookup is not coverage evidence
                if len(candidates) > 4:
                    raise ValueError("ambiguous payout command history")
                if candidates and not budget.admission_open:
                    return {
                        **state,
                        "candidates": sorted(candidates),
                    }, None
            if anchor is None:
                if cursor is not None:
                    raise ValueError("payout cursor lacks anchor")
                tip = await admitted(reader.masterchain_head)
                seqno = masterchain_head_seqno(
                    "toncenter", tip, network=settings.TON_NETWORK
                )
                head = tip["last"]
                root, file = (
                    hash_bytes(head["root_hash"]).hex(),
                    hash_bytes(head["file_hash"]).hex(),
                )
                historical = await admitted(
                    reader.historical_masterchain_block, seqno
                )
                blocks = historical.get("blocks")
                if (
                    not isinstance(blocks, list)
                    or len(blocks) != 1
                    or not _pinned_masterchain_matches(
                        blocks[0], seqno=seqno, root=root, file=file
                    )
                ):
                    raise ValueError(
                        "payout masterchain snapshot identity mismatch"
                    )
                snapshot = unsigned_int(blocks[0]["gen_utime"])
                account = await admitted(
                    reader.historical_account_state, sender, seqno=seqno
                )
                if not _pinned_masterchain_matches(
                    account["block_id"],
                    seqno=seqno,
                    root=root,
                    file=file,
                ):
                    raise ValueError(
                        "payout account snapshot identity mismatch"
                    )
                last = account["last_transaction_id"]
                hash_, lt = (
                    hash_bytes(last["hash"]).hex(),
                    unsigned_int(last["lt"]),
                )
                if (
                    (lt == 0) != (hash_ == "0" * 64)
                    or not 0 <= lt < 2**64
                    or snapshot <= 0
                ):
                    raise ValueError("invalid payout account anchor")
                if covered is not None and (
                    seqno < covered[2]
                    or snapshot < covered[5]
                    or (
                        seqno == covered[2]
                        and [root, file, snapshot, hash_, lt]
                        != [
                            covered[3],
                            covered[4],
                            covered[5],
                            covered[0],
                            covered[1],
                        ]
                    )
                ):
                    raise ValueError("payout finalized head conflict")
                if lt == 0:
                    if covered is not None:
                        raise ValueError(
                            "payout account head regressed"
                        )
                elif covered is not None and lt <= int(covered[1]):
                    if [hash_, lt] != covered[:2]:
                        raise ValueError(
                            "payout account head regressed or changed"
                        )
                    # A newer pinned account state attests the same last
                    # transaction. Existing verified coverage is
                    # unchanged.
                    covered = [hash_, lt, seqno, root, file, snapshot]
                else:
                    anchor = [seqno, root, file, snapshot, hash_, lt]
                    cursor = [hash_, lt, snapshot]
            else:
                if (
                    len(anchor) != 6
                    or cursor is None
                    or len(cursor) != 3
                ):
                    raise ValueError("invalid payout anchor/cursor")
                seqno, root, file, snapshot, hash_, lt = anchor
                historical = await admitted(
                    reader.historical_masterchain_block, seqno
                )
                blocks = historical.get("blocks")
                if (
                    not isinstance(blocks, list)
                    or len(blocks) != 1
                    or not _pinned_masterchain_matches(
                        blocks[0], seqno=seqno, root=root, file=file
                    )
                    or unsigned_int(blocks[0]["gen_utime"]) != snapshot
                ):
                    raise ValueError("payout resume anchor conflict")

            if anchor is not None:
                (
                    seqno,
                    anchor_root,
                    anchor_file,
                    snapshot,
                    anchor_hash,
                    anchor_lt,
                ) = anchor
                advanced = False
                for _ in range(4):
                    try:
                        key, expected_lt, previous_time = cursor
                        if (
                            hash_bytes(key).hex() != key
                            or not 0 < expected_lt <= anchor_lt
                            or not 0 < previous_time <= snapshot
                        ):
                            raise ValueError(
                                "invalid payout predecessor cursor"
                            )
                        if covered is not None and expected_lt <= int(
                            covered[1]
                        ):
                            if [key, expected_lt] != covered[:2]:
                                raise ValueError(
                                    "payout predecessor gap"
                                )
                            covered, anchor, cursor = (
                                [
                                    anchor_hash,
                                    anchor_lt,
                                    seqno,
                                    anchor_root,
                                    anchor_file,
                                    snapshot,
                                ],
                                None,
                                None,
                            )
                            break
                        exact = await admitted(
                            reader.exact_transaction, key
                        )
                        rows = exact.get("transactions")
                        if not isinstance(rows, list) or len(rows) != 1:
                            raise ValueError(
                                
                                    'missing or ambiguous payout '
                                    'predecessor'
                                
                            )
                        row = rows[0]
                        timestamp = unsigned_int(row.get("now"))
                        if (
                            hash_bytes(row.get("hash")).hex() != key
                            or unsigned_int(row.get("lt"))
                            != expected_lt
                            or _address(row.get("account")) != sender
                            or not 0 < timestamp <= previous_time
                        ):
                            raise ValueError(
                                "payout predecessor identity conflict"
                            )
                        await _finality_for_transaction(
                            admitted,
                            reader,
                            "toncenter",
                            settings.TON_NETWORK,
                            seqno,
                            row,
                            key,
                            block_evidence=block_evidence,
                        )
                        if covered is None and timestamp < max(
                            1, issued_at - 30
                        ):
                            covered, anchor, cursor = (
                                [
                                    anchor_hash,
                                    anchor_lt,
                                    seqno,
                                    anchor_root,
                                    anchor_file,
                                    snapshot,
                                ],
                                None,
                                None,
                            )
                            break
                        next_candidates = (
                            candidates
                            | _candidate_commitments(
                                row,
                                sender=sender,
                                recipient=recipient,
                                amount_atomic=amount_atomic,
                                query_id=query_id,
                            )
                        )
                        if len(next_candidates) > 4:
                            raise ValueError(
                                "ambiguous payout command history"
                            )
                        prev_hash, prev_lt = account_predecessor(
                            "toncenter", row
                        )
                        if prev_lt == 0:
                            if (
                                prev_hash != bytes(32)
                                or covered is not None
                            ):
                                raise ValueError(
                                    
                                        'invalid payout chain genesis '
                                        'or missing covered anchor'
                                    
                                )
                            candidates = next_candidates
                            covered, anchor, cursor = (
                                [
                                    anchor_hash,
                                    anchor_lt,
                                    seqno,
                                    anchor_root,
                                    anchor_file,
                                    snapshot,
                                ],
                                None,
                                None,
                            )
                            break
                        if (
                            prev_hash == bytes(32)
                            or not 0 < prev_lt < expected_lt
                        ):
                            raise ValueError(
                                "invalid payout predecessor"
                            )
                        candidates = next_candidates
                        cursor = [prev_hash.hex(), prev_lt, timestamp]
                        advanced = True
                    except Exception:
                        if not advanced:
                            raise
                        # The cursor was derived from a fully verified
                        # prior
                        # row. Retain that exact predecessor even if
                        # this row
                        # is missing, malformed or out of budget; never
                        # skip it.
                        break

    except Exception:
        # Preserve candidates even when sender coverage is incomplete.
        if sorted(candidates) != state["candidates"]:
            return {**state, "candidates": sorted(candidates)}, None
        raise

    checkpoint = {
        "covered": covered,
        "anchor": anchor,
        "cursor": cursor,
        "candidates": sorted(candidates),
    }
    # Unresolved commitments remain durable while verified chain
    # progress advances.
    return checkpoint, None
