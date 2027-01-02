"""Strict comparison evidence, not a new settlement identity or DTO."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass
from typing import Any, Literal

from app.integrations.ton_sdk_pagination import unsigned_int
from app.lib.ton_address import canonicalize_ton_address


def hash_bytes(value: object) -> bytes:
    """Compare binary hash encodings without changing stored tx_hash."""
    if not isinstance(value, str):
        raise ValueError("missing transaction hash")
    if re.fullmatch(r"[0-9a-fA-F]{64}", value):
        return bytes.fromhex(value)
    if not re.fullmatch(
        r"(?:[A-Za-z0-9+/]{43}|[A-Za-z0-9_-]{43})=?", value
    ):
        raise ValueError("invalid transaction hash")
    try:
        result = base64.b64decode(
            value.rstrip("=") + "=",
            altchars=b"-_",
            validate=True,
        )
    except (ValueError, binascii.Error) as exc:
        raise ValueError("invalid transaction hash") from exc
    if len(result) != 32:
        raise ValueError("invalid transaction hash length")
    if base64.urlsafe_b64encode(result).decode().rstrip("=") != (
        value.rstrip("=").replace("+", "-").replace("/", "_")
    ):
        raise ValueError("noncanonical transaction hash encoding")
    return result


def _address(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("address")
    if not isinstance(value, str):
        raise ValueError("missing address")
    return canonicalize_ton_address(value)


@dataclass(frozen=True, slots=True)
class TransferObservation:
    provider: Literal["tonapi", "toncenter"]
    source_hash: str
    hash_binary: bytes
    source: str
    destination: str
    master: str
    atomic: int
    utime: int
    lt: int


def jetton_observation(
    provider: Literal["tonapi", "toncenter"],
    row: dict[str, Any],
) -> TransferObservation:
    (
        'Strictly normalize identity fields for read-only equivalence '
        'tests.\n\n    This does not establish trace success, wallet '
        'ownership, memo, finality\n    or historical settlement '
        'identity. Never pass it to financial services.\n    '
    )
    if provider == "tonapi":
        jetton = row.get("jetton")
        if not isinstance(jetton, dict):
            raise ValueError("missing jetton master")
        master = jetton.get("address")
        lt, utime = row.get("lt"), row.get("utime")
    elif provider == "toncenter":
        master = row.get("jetton_master")
        lt, utime = (
            row.get("transaction_lt"),
            row.get("transaction_now"),
        )
    else:
        raise ValueError("unsupported provider")
    raw_hash = row.get("transaction_hash")
    if not isinstance(raw_hash, str):
        raise ValueError("missing transaction hash")
    identity = hash_bytes(raw_hash)
    amount, timestamp = (
        unsigned_int(row.get("amount")),
        unsigned_int(utime),
    )
    logical_time = unsigned_int(lt)
    # TEP-74 amount is VarUInteger 16 (at most 15 bytes); LT is uint64.
    if (
        not 0 < amount < 2**120
        or timestamp == 0
        or not 0 < logical_time < 2**64
    ):
        raise ValueError("invalid transfer amount, time or LT")
    return TransferObservation(
        provider=provider,
        source_hash=raw_hash,
        hash_binary=identity,
        source=_address(row.get("source")),
        destination=_address(row.get("destination")),
        master=_address(master),
        atomic=amount,
        utime=timestamp,
        lt=logical_time,
    )


def jetton_direction(obs: TransferObservation, *, owner: str) -> str:
    (
        'Classify the owner role without authorizing a financial '
        'disposition.'
    )
    expected = _address(owner)
    if obs.source == expected and obs.destination == expected:
        return "self_transfer"
    if obs.destination == expected:
        return "incoming"
    if obs.source == expected:
        return "outgoing"
    raise ValueError("Jetton transfer outside owner scope")


@dataclass(frozen=True, slots=True)
class NativeObservation:
    provider: Literal["tonapi", "toncenter"]
    source_hash: str
    hash_binary: bytes
    message_hash: bytes
    source: str
    destination: str
    atomic: int
    utime: int
    lt: int
    initial_credit: bool = False
    initial_credit_memo: str | None = None


def nondeposit_external_command(
    provider: str, row: dict[str, Any], *, account: str
) -> str | None:
    (
        'Strict external inbound zero-value classification, not '
        'durable outcome.\n\n    An external wallet command can create '
        'outbound messages but cannot itself\n    be an inbound '
        'native/Jetton deposit. Do not classify an internal, bounced,\n'
        '    unknown or missing message from the absence of a decoded '
        'comment.\n    Caller must prove exact account, finality and '
        'persistence separately.\n    '
    )
    if provider not in ("tonapi", "toncenter"):
        raise ValueError("unsupported provider")
    expected = _address(account)
    if _address(row.get("account")) != expected:
        raise ValueError("wrong account")
    message = row.get("in_msg")
    if not isinstance(message, dict):
        return None
    if provider == "tonapi":
        if message.get("msg_type") != "ext_in_msg":
            return None
    else:
        # The indexed API does not expose a reliable message type in all
        # responses.
        # Only explicit ext_in_msg is accepted, never inferred from null
        # source.
        if message.get("msg_type") != "ext_in_msg":
            return None
        if row.get("emulated") is True:
            return None
    if (
        message.get("source") is not None
        or _address(message.get("destination")) != expected
        or unsigned_int(message.get("value")) != 0
        or message.get("bounced") is not False
    ):
        return None
    hash_bytes(row.get("hash"))
    hash_bytes(message.get("hash"))
    if (
        unsigned_int(row.get("lt")) == 0
        or unsigned_int(
            row.get("utime" if provider == "tonapi" else "now")
        )
        == 0
    ):
        raise ValueError("invalid external command identity")
    return "external_zero_value_command"


def external_command_outgoing_evidence(
    provider: str,
    history: dict[str, Any],
    exact_page: dict[str, Any],
    *,
    account: str,
) -> tuple[dict[str, Any], ...]:
    (
        'Bind outgoing native messages to the exact external-command '
        'transaction.\n\n    This is source-side evidence only; '
        'delivery, withdrawal reconciliation and\n    durable '
        'disposition are separate. Missing, ambiguous or conflicting '
        'fields\n    must not be interpreted as absence of outgoing '
        'operations.\n    '
    )
    if provider == "toncenter":
        rows = exact_page.get("transactions")
        if (
            not isinstance(rows, list)
            or len(rows) != 1
            or not isinstance(rows[0], dict)
        ):
            raise ValueError("ambiguous exact external command")
        exact = rows[0]
    elif provider == "tonapi":
        exact = exact_page
    else:
        raise ValueError("unsupported provider")
    expected = _address(account)
    time_key = "utime" if provider == "tonapi" else "now"

    def identity(row):
        if (
            nondeposit_external_command(provider, row, account=expected)
            is None
        ):
            raise ValueError("not an explicit external command")
        return (
            hash_bytes(row.get("hash")),
            unsigned_int(row.get("lt")),
            unsigned_int(row.get(time_key)),
            hash_bytes(row["in_msg"].get("hash")),
        )

    if identity(history) != identity(exact):
        raise ValueError("external command history/exact conflict")

    def messages(row):
        raw = row.get("out_msgs")
        if not isinstance(raw, list):
            raise ValueError("missing outbound messages")
        found = {}
        for message in raw:
            if (
                not isinstance(message, dict)
                or message.get("msg_type") != "int_msg"
            ):
                raise ValueError("unqualified outbound message type")
            if (
                _address(message.get("source")) != expected
                or message.get("bounced") is not False
            ):
                raise ValueError("unqualified outbound message source")
            key = hash_bytes(message.get("hash")).hex()
            lt = unsigned_int(message.get("created_lt"))
            atomic = unsigned_int(message.get("value"))
            if (
                key in found
                or not 0 < lt < 2**64
                or not 0 <= atomic < 2**120
            ):
                raise ValueError(
                    "invalid or duplicate outgoing message"
                )
            found[key] = {
                "message_hash": key,
                "source": expected,
                "destination": _address(message.get("destination")),
                "atomic": atomic,
                "created_lt": lt,
            }
        return found

    listed, verified = messages(history), messages(exact)
    if listed != verified:
        raise ValueError("outbound history/exact conflict")
    return tuple(verified[k] for k in sorted(verified))


def _initial_native_credit(
    provider: Literal["tonapi", "toncenter"],
    row: dict[str, Any],
    message: dict[str, Any],
) -> bool:
    """Narrow first funding exception for a nonexist -> uninit account.

    Only explicit non-bounceable, full-value, zero-fee credit without
    compute or outgoing messages qualifies. History, trace and finality
    must still be independently verified.
    """
    if (
        row.get("orig_status") != "nonexist"
        or row.get("end_status") != "uninit"
        or row.get("out_msgs") != []
        or message.get("bounce") is not False
        or message.get("bounced") is not False
        or unsigned_int(row.get("total_fees")) != 0
        or _opcode(provider, message) != 0
        or not decoded_native_memo(provider, message)
    ):
        return False
    if provider == "tonapi":
        if (
            row.get("success") is not True
            or row.get("aborted") is not True
            or row.get("destroyed") is not False
            or row.get("emulated", False) is not False
            or message.get("msg_type") != "int_msg"
            or any(
                row.get(key) is not None
                for key in (
                    "storage_phase", "action_phase", "bounce_phase"
                )
            )
        ):
            return False
        credit = row.get("credit_phase")
        compute = row.get("compute_phase")
        if (
            not isinstance(credit, dict)
            or unsigned_int(credit.get("fees_collected")) != 0
            or not isinstance(compute, dict)
            or compute.get("skipped") is not True
            or compute.get("skip_reason") != "cskip_no_state"
        ):
            return False
    else:
        desc = row.get("description")
        if (
            not isinstance(desc, dict)
            or desc.get("aborted") is not True
            or desc.get("destroyed") is not False
            or row.get("emulated") is not False
            or message.get("msg_type") not in (None, "int_msg")
            or any(
                desc.get(key) is not None
                for key in ("action", "action_ph", "bounce", "bounce_ph")
            )
        ):
            return False
        credit = desc.get("credit_ph")
        compute = desc.get("compute_ph")
        storage = desc.get("storage_ph")
        if (
            not isinstance(credit, dict)
            or unsigned_int(credit.get("fees_collected", 0)) != 0
            or unsigned_int(credit.get("due_fees_collected", 0)) != 0
            or not isinstance(compute, dict)
            or compute.get("skipped") is not True
            or compute.get("reason") != "no_state"
            or not isinstance(storage, dict)
            or unsigned_int(storage.get("storage_fees_collected")) != 0
            or storage.get("status_change") != "unchanged"
        ):
            return False
    amount = unsigned_int(message.get("value"))
    return (
        0 < amount < 2**120
        and unsigned_int(credit.get("credit")) == amount
    )


def native_observation(
    provider: Literal["tonapi", "toncenter"],
    row: dict[str, Any],
    *,
    expected_account: str,
) -> NativeObservation:
    (
        'Extract exact inbound native message evidence for comparison '
        'only.\n\n    A non-aborted transaction is not a proof of '
        'finality or of an independent\n    native payment (e.g. '
        'Jetton forwarding gas). Do not settle from this DTO.\n    '
    )
    message = row.get("in_msg")
    if not isinstance(message, dict):
        raise ValueError("missing inbound message")
    initial_credit = False
    if provider == "tonapi":
        if row.get("aborted") is True:
            initial_credit = _initial_native_credit(
                provider, row, message
            )
        if (
            row.get("success") is not True
            or (row.get("aborted") is not False and not initial_credit)
            or message.get("msg_type") != "int_msg"
        ):
            raise ValueError("unqualified TonAPI transaction")
        timestamp = unsigned_int(row.get("utime"))
    elif provider == "toncenter":
        description = row.get("description")
        if (
            isinstance(description, dict)
            and description.get("aborted") is True
        ):
            initial_credit = _initial_native_credit(
                provider, row, message
            )
        if (
            not isinstance(description, dict)
            or (
                description.get("aborted") is not False
                and not initial_credit
            )
            or row.get("emulated") is True
        ):
            raise ValueError("unqualified TON Center transaction")
        timestamp = unsigned_int(row.get("now"))
    else:
        raise ValueError("unsupported provider")
    if message.get("bounced") is not False:
        raise ValueError("bounced or unknown inbound message")
    expected = _address(expected_account)
    destination = _address(message.get("destination"))
    if (
        destination != expected
        or _address(row.get("account")) != expected
    ):
        raise ValueError("unexpected receiving account")
    amount, lt = (
        unsigned_int(message.get("value")),
        unsigned_int(row.get("lt")),
    )
    if amount == 0 or timestamp == 0 or lt == 0:
        raise ValueError("invalid native amount, time or LT")
    raw_hash = row.get("hash")
    if not isinstance(raw_hash, str):
        raise ValueError("missing transaction hash")
    return NativeObservation(
        provider=provider,
        source_hash=raw_hash,
        hash_binary=hash_bytes(raw_hash),
        message_hash=hash_bytes(message.get("hash")),
        source=_address(message.get("source")),
        destination=destination,
        atomic=amount,
        utime=timestamp,
        lt=lt,
        initial_credit=initial_credit,
        initial_credit_memo=(
            decoded_native_memo(provider, message)
            if initial_credit
            else None
        ),
    )


def same_native_observation(
    left: NativeObservation, right: NativeObservation
) -> bool:
    (
        'Compare independent provider observations, never rewrite a '
        'stored hash.'
    )
    return left.provider != right.provider and (
        left.hash_binary,
        left.message_hash,
        left.source,
        left.destination,
        left.atomic,
        left.utime,
        left.lt,
        left.initial_credit,
        left.initial_credit_memo,
    ) == (
        right.hash_binary,
        right.message_hash,
        right.source,
        right.destination,
        right.atomic,
        right.utime,
        right.lt,
        right.initial_credit,
        right.initial_credit_memo,
    )


def native_trace_evidence(
    provider: Literal["tonapi", "toncenter"],
    history: NativeObservation,
    tx: dict[str, Any],
    *,
    expected_account: str,
) -> tuple[str, str | None]:
    (
        'Require identical native history/trace fields before '
        'classifying payload.\n\n    A Jetton notification carries '
        'native forwarding value, not an independent\n    native '
        'deposit. Unknown opcodes are never classified as a text '
        'payment.\n    This is observation only, not proof of '
        'independent settlement eligibility.\n    '
    )
    trace = native_observation(
        provider, tx, expected_account=expected_account
    )
    if (
        trace.provider,
        trace.hash_binary,
        trace.message_hash,
        trace.source,
        trace.destination,
        trace.atomic,
        trace.utime,
        trace.lt,
        trace.initial_credit,
        trace.initial_credit_memo,
    ) != (
        history.provider,
        history.hash_binary,
        history.message_hash,
        history.source,
        history.destination,
        history.atomic,
        history.utime,
        history.lt,
        history.initial_credit,
        history.initial_credit_memo,
    ):
        raise ValueError("native history/trace evidence conflict")
    message = tx["in_msg"]
    raw_opcode = message.get(
        "op_code" if provider == "tonapi" else "opcode"
    )
    if raw_opcode is not None:
        opcode = _opcode(provider, message)
        if opcode in (0x7362D09C, 0x178D4519, 0x0F8A7EA5, 0xD53276DB):
            return "jetton_protocol_value", None
        if opcode != 0:
            return "unknown_payload", None
    memo = decoded_native_memo(provider, message)
    if memo is None:
        return "unknown_payload", None
    if raw_opcode is None:
        return "unproven_comment_opcode", None
    return "text_comment_candidate", memo


def decoded_native_memo(
    provider: Literal["tonapi", "toncenter"],
    message: dict[str, Any],
) -> str | None:
    (
        'Read a typed decoded comment without guessing base64 or '
        'stripping data.\n\n    Unknown/binary payloads remain '
        'unknown. A decoded comment alone is not\n    authenticated '
        'payment evidence; the message and trace must be verified.\n   '
        ' '
    )
    if provider == "tonapi":
        if message.get("decoded_op_name") != "text_comment":
            return None
        body = message.get("decoded_body")
        field = "text"
    elif provider == "toncenter":
        content = message.get("message_content")
        body = (
            content.get("decoded")
            if isinstance(content, dict)
            else None
        )
        if (
            not isinstance(body, dict)
            or body.get("type") != "text_comment"
        ):
            return None
        field = "comment"
    else:
        raise ValueError("unsupported provider")
    value = body.get(field) if isinstance(body, dict) else None
    if not isinstance(value, str):
        raise ValueError("invalid decoded text comment")
    return value


def trace_transactions(
    provider: Literal["tonapi", "toncenter"],
    page: dict[str, Any],
    *,
    max_nodes: int = 1000,
) -> dict[bytes, dict[str, Any]]:
    (
        'Find exactly one requested transaction; reject incomplete '
        'evidence.\n\n    This is membership evidence only. No '
        'finality or payment classification\n    is inferred from a '
        'successful lookup or a masterchain sequence alone.\n    '
    )
    if type(max_nodes) is not int or max_nodes < 1:
        raise ValueError("invalid trace budget")
    found: dict[bytes, dict[str, Any]] = {}
    seen: set[bytes] = set()
    if provider == "tonapi":
        pending = [page]
        while pending:
            node = pending.pop()
            if not isinstance(node, dict) or (
                node.get("emulated") is not None
                and node.get("emulated") is not False
            ):
                raise ValueError("invalid or emulated trace")
            tx = node.get("transaction")
            if not isinstance(tx, dict):
                raise ValueError("missing trace transaction")
            identity = hash_bytes(tx.get("hash"))
            if identity in seen or len(seen) >= max_nodes:
                raise ValueError("duplicate or oversized trace")
            seen.add(identity)
            found[identity] = tx
            children = node.get("children")
            if children is not None:
                if (
                    not isinstance(children, list)
                    or len(pending) + len(children) + len(seen)
                    > max_nodes
                ):
                    raise ValueError("invalid trace children or budget")
                pending.extend(children)
    elif provider == "toncenter":
        traces = page.get("traces")
        if not isinstance(traces, list) or len(traces) != 1:
            raise ValueError("missing or ambiguous trace")
        trace = traces[0]
        if (
            not isinstance(trace, dict)
            or trace.get("is_incomplete") is not False
        ):
            raise ValueError("incomplete or unknown trace")
        if trace.get("warning"):
            raise ValueError("trace warning")
        txs = trace.get("transactions")
        if not isinstance(txs, dict) or not 0 < len(txs) <= max_nodes:
            raise ValueError("missing or oversized trace transactions")
        for key, tx in txs.items():
            identity = hash_bytes(key)
            if (
                not isinstance(tx, dict)
                or hash_bytes(tx.get("hash")) != identity
                or identity in seen
            ):
                raise ValueError(
                    "inconsistent trace transaction identity"
                )
            seen.add(identity)
            found[identity] = tx
    else:
        raise ValueError("unsupported provider")
    return found


def account_predecessor(
    provider: str, row: dict[str, Any], *, usdt_library: bool = False
) -> tuple[bytes, int]:
    (
        'Use exact raw TonAPI transaction header when explicit links '
        'are absent.\n\n    Real TonAPI JSON has raw but no '
        'prev_trans_* fields. Verify its ordinary\n    cell root '
        'against tx hash and bind account, LT and time before using '
        'links.\n    If both representations exist they must agree. No '
        'raw identity rewrite.\n    '
    )
    if usdt_library and (provider != "tonapi" or "raw" not in row):
        raise ValueError("pinned USDT transaction BoC required")
    if provider == "tonapi" and "raw" in row:
        from app.integrations.ton_jetton_body import (
            decode_transaction_header,
            decode_usdt_transaction_header,
        )

        if usdt_library:
            identity, account, lt, prev_hash, prev_lt, now, orig, end = (
                decode_usdt_transaction_header(row["raw"])
            )
            if row.get("orig_status") != orig or row.get("end_status") != end:
                raise ValueError("raw transaction account status conflict")
        else:
            identity, account, lt, prev_hash, prev_lt, now = (
                decode_transaction_header(row["raw"])
            )
        if (
            identity != hash_bytes(row.get("hash"))
            or _address(row.get("account")).split(":")[-1] != account
            or lt != unsigned_int(row.get("lt"))
            or now != unsigned_int(row.get("utime"))
            or (
                "prev_trans_hash" in row
                and hash_bytes(row["prev_trans_hash"]) != prev_hash
            )
            or (
                "prev_trans_lt" in row
                and unsigned_int(row["prev_trans_lt"]) != prev_lt
            )
        ):
            raise ValueError("raw transaction header conflict")
        return prev_hash, prev_lt
    if provider not in ("tonapi", "toncenter"):
        raise ValueError("unsupported provider")
    return hash_bytes(row.get("prev_trans_hash")), unsigned_int(
        row.get("prev_trans_lt")
    )


def account_chain_window(
    provider: Literal["tonapi", "toncenter"],
    rows: list[dict[str, Any]],
    *,
    account: str,
    anchor_hash: str,
    anchor_lt: int,
    snapshot_utime: int,
    window_start: int,
    window_end: int,
    usdt_library: bool = False,
) -> tuple[bytes, ...]:
    (
        'Check structural continuity of an account history against an '
        'explicit anchor.\n\n    The caller must independently prove '
        'the finalized account-state snapshot\n    and its '
        'last-transaction hash/LT, transaction inclusion, wallet '
        'ownership\n    and durable disposition of EVERY returned '
        'in-window transaction. This\n    pure check does NOT '
        'establish an authenticated anchor, indexer coverage,\n    '
        'absence of transfers or permission to advance a financial '
        'watermark.\n\n    A predecessor before the inclusive start or '
        'explicit zero genesis is\n    required; endpoint exhaustion '
        'or a missing predecessor is not enough.\n    '
    )
    if usdt_library and provider != "tonapi":
        raise ValueError("pinned USDT raw proof requires TonAPI")
    if provider not in ("tonapi", "toncenter"):
        raise ValueError("unsupported account chain provider")
    if (
        type(window_start) is not int
        or type(window_end) is not int
        or type(snapshot_utime) is not int
        or not 0 <= window_start < window_end < snapshot_utime
        or type(anchor_lt) is not int
        or not 0 < anchor_lt < 2**64
        or not isinstance(rows, list)
        or not 1 <= len(rows) <= 10000
    ):
        raise ValueError("invalid account chain bounds or anchor")
    expected_account = _address(account)
    expected_hash, expected_lt = hash_bytes(anchor_hash), anchor_lt
    seen = set()
    previous_time = snapshot_utime
    in_window: list[bytes] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError("invalid account chain row")
        identity = hash_bytes(row.get("hash"))
        lt = unsigned_int(row.get("lt"))
        timestamp = unsigned_int(
            row.get("utime" if provider == "tonapi" else "now")
        )
        if (
            identity in seen
            or identity != expected_hash
            or lt != expected_lt
            or _address(row.get("account")) != expected_account
            or timestamp > previous_time
            or timestamp == 0
        ):
            raise ValueError(
                "account chain gap, conflict or order error"
            )
        seen.add(identity)
        # A USDT lower-boundary transaction must also authenticate its
        # raw identity even when its predecessor is not needed.
        usdt_previous = (
            account_predecessor(provider, row, usdt_library=True)
            if usdt_library else None
        )
        if timestamp < window_start:
            if index != len(rows) - 1:
                raise ValueError("unexpected rows after lower boundary")
            return tuple(in_window)
        if timestamp <= window_end:
            in_window.append(identity)
        prev_hash, prev_lt = (
            usdt_previous if usdt_previous is not None
            else account_predecessor(provider, row)
        )
        if prev_lt == 0:
            if (
                prev_hash != bytes(32)
                or row.get("orig_status") != "nonexist"
                or index != len(rows) - 1
            ):
                raise ValueError("unproved account genesis boundary")
            return tuple(in_window)
        if prev_hash == bytes(32) or not 0 < prev_lt < lt:
            raise ValueError("invalid account predecessor")
        expected_hash, expected_lt, previous_time = (
            prev_hash,
            prev_lt,
            timestamp,
        )
    raise ValueError("uncovered account chain tail")


def trace_transaction(
    provider: Literal["tonapi", "toncenter"],
    page: dict[str, Any],
    tx_hash: str,
    *,
    max_nodes: int = 1000,
) -> dict[str, Any]:
    found = trace_transactions(provider, page, max_nodes=max_nodes)
    target = hash_bytes(tx_hash)
    if target not in found:
        raise ValueError(
            "requested trace transaction not uniquely present"
        )
    return found[target]


def toncenter_finality_observation(
    page: dict[str, Any], tx_hash: str
) -> int:
    (
        'Explicit SDK finality + exact transaction binding, not '
        'settlement proof.\n\n    Pinned SDK FinalityState has '
        'pending/confirmed/finalized. Only explicit\n    finalized and '
        'a positive masterchain reference pass this observation.\n    '
        'Network/masterchain membership and payment evidence remain '
        'separate gates.\n    '
    )
    rows = page.get("transactions")
    if (
        not isinstance(rows, list)
        or len(rows) != 1
        or not isinstance(rows[0], dict)
    ):
        raise ValueError("ambiguous finality transaction")
    row = rows[0]
    if hash_bytes(row.get("hash")) != hash_bytes(tx_hash):
        raise ValueError("finality transaction mismatch")
    if (
        row.get("finality") != "finalized"
        or row.get("emulated") is True
    ):
        raise ValueError("transaction not explicitly finalized")
    seqno = unsigned_int(row.get("mc_block_seqno"))
    if not seqno:
        raise ValueError("missing masterchain reference")
    return seqno


class JettonWalletNotIndexed(ValueError):
    (
        'An empty wallet lookup gives no evidence about historical '
        'activity.'
    )


def jetton_wallet_observation(
    provider: str, page: dict[str, Any], *, owner: str, master: str
) -> str:
    (
        'Verify a unique owner/master lookup result; not historical '
        'wallet-state proof.'
    )
    owner, master = _address(owner), _address(master)
    if provider == "tonapi":
        # Scoped /accounts/{owner}/jettons/{master}; returned master
        # must agree.
        jetton = page.get("jetton")
        if (
            not isinstance(jetton, dict)
            or _address(jetton.get("address")) != master
        ):
            raise ValueError("TonAPI wallet master mismatch")
        return _address(page.get("wallet_address"))
    if provider == "toncenter":
        rows = page.get("jetton_wallets")
        if rows == []:
            raise JettonWalletNotIndexed(
                "TON Center returned no matching Jetton wallet"
            )
        if (
            not isinstance(rows, list)
            or len(rows) != 1
            or not isinstance(rows[0], dict)
        ):
            raise ValueError("missing or ambiguous Jetton wallet")
        row = rows[0]
        if (
            _address(row.get("owner")) != owner
            or _address(row.get("jetton")) != master
        ):
            raise ValueError("TON Center wallet owner/master mismatch")
        return _address(row.get("address"))
    raise ValueError("unknown provider")


def _opcode(provider: str, message: dict[str, Any]) -> int:
    raw = message.get("op_code" if provider == "tonapi" else "opcode")
    if isinstance(raw, str) and re.fullmatch(
        r"0[xX][0-9a-fA-F]{1,8}", raw
    ):
        return int(raw, 16)
    n = unsigned_int(raw)
    if n >= 2**32:
        raise ValueError("invalid opcode")
    return n


def _successful_jetton_tx(provider: str, tx: dict[str, Any]) -> None:
    if provider == "tonapi":
        if (
            tx.get("success") is not True
            or tx.get("aborted") is not False
        ):
            raise ValueError("failed TonAPI Jetton transaction")
        compute, action = (
            tx.get("compute_phase"),
            tx.get("action_phase"),
        )
    else:
        description = tx.get("description")
        if (
            not isinstance(description, dict)
            or description.get("aborted") is not False
            or tx.get("emulated") is True
        ):
            raise ValueError("failed TON Center Jetton transaction")
        compute, action = (
            description.get("compute_ph"),
            description.get("action"),
        )
    if (
        not isinstance(compute, dict)
        or compute.get("success") is not True
        or compute.get("skipped") is not False
    ):
        raise ValueError("unproven Jetton compute")
    if (
        not isinstance(action, dict)
        or action.get("success") is not True
    ):
        raise ValueError("unproven Jetton action")


def _message_body_agreement(
    provider: str, outgoing: dict[str, Any], incoming: dict[str, Any]
) -> bool:
    (
        'Compare two copies of raw body evidence, not a decoded TL-B '
        'proof.\n\n    An absent body is unknown. Two conflicting '
        'copies of the same message\n    cannot be used for a '
        'qualified transfer. No heuristic payload decoding.\n    '
    )

    def body(message: dict[str, Any]) -> object:
        if provider == "tonapi":
            return message.get("raw_body")
        content = message.get("message_content")
        return (
            content.get("body") if isinstance(content, dict) else None
        )

    left, right = body(outgoing), body(incoming)
    if left is None or right is None:
        return False
    if (
        not isinstance(left, str)
        or not left
        or not isinstance(right, str)
        or not right
    ):
        raise ValueError("malformed raw message body")
    if left != right:
        raise ValueError("conflicting raw message body")
    return True


def jetton_notification_link(
    provider: Literal["tonapi", "toncenter"],
    row: dict[str, Any],
    trace: dict[str, Any],
    *,
    recipient: str,
    recipient_jetton_wallet: str,
    sender_jetton_wallet: str,
) -> dict[str, Any]:
    (
        'Prove the exact message edges of a candidate TEP-74 notified '
        'transfer.\n\n    Source hash must identify a member of the '
        'matched transfer path. Query ID,\n    amount and payload '
        'still require independently qualified message decoding.\n    '
        'Never treat the returned notification/recipient transaction '
        'as settlement ID.\n    '
    )
    obs = jetton_observation(provider, row)
    recipient, receiver_wallet, sender_wallet = map(
        _address,
        (recipient, recipient_jetton_wallet, sender_jetton_wallet),
    )
    if obs.destination != recipient or sender_wallet == receiver_wallet:
        raise ValueError("unexpected Jetton recipient or self-transfer")
    if provider == "toncenter" and (
        row.get("transaction_aborted") is not False
        or _address(row.get("source_wallet")) != sender_wallet
    ):
        raise ValueError("unqualified TON Center transfer")
    found = trace_transactions(provider, trace)
    if obs.hash_binary not in found:
        raise ValueError("missing source transaction")
    origin_tx = found[obs.hash_binary]
    origin_lt = unsigned_int(origin_tx.get("lt"))
    # TonAPI Jetton history may use the internal message creation LT
    # rather
    # than the receiving transaction LT. Qualify that alias only after
    # the
    # exact sender/receiver message edge has been established below.
    if origin_lt != obs.lt and provider != "tonapi":
        raise ValueError("Jetton history/trace LT conflict")
    if (
        unsigned_int(
            origin_tx.get("utime" if provider == "tonapi" else "now")
        )
        != obs.utime
    ):
        raise ValueError("Jetton history/trace time conflict")
    matches: list[dict[str, Any]] = []
    for recv_id, recv in found.items():
        if _address(recv.get("account")) != receiver_wallet:
            continue
        incoming = recv.get("in_msg")
        if (
            not isinstance(incoming, dict)
            or incoming.get("bounced") is not False
        ):
            continue
        if (
            _address(incoming.get("source")) != sender_wallet
            or _address(incoming.get("destination")) != receiver_wallet
        ):
            continue
        if _opcode(provider, incoming) != 0x178D4519:
            continue
        _successful_jetton_tx(provider, recv)
        internal_hash = hash_bytes(incoming.get("hash"))
        parents = []
        for send_id, send in found.items():
            if _address(send.get("account")) != sender_wallet:
                continue
            messages = send.get("out_msgs")
            if not isinstance(messages, list):
                raise ValueError("missing sender messages")
            for msg in messages:
                if (
                    isinstance(msg, dict)
                    and hash_bytes(msg.get("hash")) == internal_hash
                ):
                    if (
                        _address(msg.get("source")) != sender_wallet
                        or _address(msg.get("destination"))
                        != receiver_wallet
                        or msg.get("bounced") is not False
                        or _opcode(provider, msg) != 0x178D4519
                    ):
                        raise ValueError(
                            "inconsistent internal transfer edge"
                        )
                    _successful_jetton_tx(provider, send)
                    parents.append(
                        (
                            send_id,
                            _message_body_agreement(
                                provider, msg, incoming
                            ),
                        )
                    )
        if len(parents) != 1:
            continue
        messages = recv.get("out_msgs")
        if not isinstance(messages, list):
            raise ValueError("missing receiver messages")
        notification_present = False
        for msg in messages:
            if not isinstance(msg, dict):
                raise ValueError("invalid receiver message")
            if msg.get("destination") is None:
                continue
            if _address(msg["destination"]) != recipient:
                continue
            if _opcode(provider, msg) != 0x7362D09C:
                continue
            notification_present = True
            if msg.get("bounced") is not False:
                raise ValueError("bounced or unknown notification")
            if _address(msg.get("source")) != receiver_wallet:
                raise ValueError("unexpected notification sender")
            notice_hash = hash_bytes(msg.get("hash"))
            for owner_id, owner_tx in found.items():
                notice = owner_tx.get("in_msg")
                if _address(
                    owner_tx.get("account")
                ) != recipient or not isinstance(notice, dict):
                    continue
                if hash_bytes(notice.get("hash")) != notice_hash:
                    continue
                if (
                    _address(notice.get("source")) != receiver_wallet
                    or _address(notice.get("destination")) != recipient
                    or notice.get("bounced") is not False
                    or _opcode(provider, notice) != 0x7362D09C
                ):
                    raise ValueError("inconsistent notification edge")
                # The user's ordinary TON wallet may skip compute. Do
                # not infer
                # token credit from native TON notification success
                # alone.
                if obs.hash_binary not in (
                    parents[0][0],
                    recv_id,
                    owner_id,
                ):
                    continue
                matches.append(
                    {
                        "source_transaction": obs.source_hash,
                        "sender_tx": parents[0][0].hex(),
                        "receiver_tx": recv_id.hex(),
                        "notification_tx": owner_id.hex(),
                        "internal_message": internal_hash.hex(),
                        "notification_message": notice_hash.hex(),
                        "recipient_wallet": receiver_wallet,
                        "sender_wallet": sender_wallet,
                        "notification": notice,
                        "internal_transfer": incoming,
                        "internal_body_agreement": parents[0][1],
                        (
                            'notification_body_agreement'
                        ): _message_body_agreement(
                            provider, msg, notice
                        ),
                    }
                )
        # A zero-forward transfer has no notification by TEP-74. Only
        # accept
        # the positive sender/receiver path with decoded zero forward
        # amount,
        # never infer the absence of a notification from an incomplete
        # trace.
        if (
            not notification_present
            and parents[0][1]
            and obs.hash_binary in (parents[0][0], recv_id)
        ):
            from app.integrations.ton_jetton_body import (
                decode_jetton_body,
            )

            body = decode_jetton_body(
                provider, incoming, opcode=0x178D4519
            )
            if body.forward_ton_atomic == 0:
                matches.append(
                    {
                        "source_transaction": obs.source_hash,
                        "sender_tx": parents[0][0].hex(),
                        "receiver_tx": recv_id.hex(),
                        "notification_tx": None,
                        "internal_message": internal_hash.hex(),
                        "notification_message": None,
                        "recipient_wallet": receiver_wallet,
                        "sender_wallet": sender_wallet,
                        "notification": None,
                        "internal_transfer": incoming,
                        "internal_body_agreement": True,
                        "notification_body_agreement": False,
                    }
                )
    if len(matches) != 1:
        raise ValueError("missing or ambiguous Jetton transfer path")
    path = matches[0]
    if origin_lt != obs.lt:
        # The history hash must be the receiver transaction, not an
        # arbitrary
        # trace member. Both copies of its linked internal message must
        # agree.
        if (
            obs.hash_binary.hex() != path["receiver_tx"]
            or obs.lt >= origin_lt
        ):
            raise ValueError("Jetton history/trace LT conflict")
        incoming = path["internal_transfer"]
        outgoing = [
            m
            for m in found[bytes.fromhex(path["sender_tx"])]["out_msgs"]
            if hash_bytes(m.get("hash"))
            == bytes.fromhex(path["internal_message"])
        ]
        if (
            len(outgoing) != 1
            or unsigned_int(incoming.get("created_lt")) != obs.lt
            or unsigned_int(outgoing[0].get("created_lt")) != obs.lt
            or not path["internal_body_agreement"]
        ):
            raise ValueError(
                "Jetton history/internal message LT conflict"
            )
    return path


def jetton_payload_evidence(
    provider: Literal["tonapi", "toncenter"],
    row: dict[str, Any],
    path: dict[str, Any],
) -> dict[str, Any]:
    (
        'Compare actual TL-B bodies with the transfer history, never '
        'settle.'
    )
    from app.integrations.ton_jetton_body import decode_jetton_body

    obs = jetton_observation(provider, row)
    if path.get("internal_body_agreement") is not True:
        raise ValueError("missing paired internal body evidence")
    internal = decode_jetton_body(
        provider, path["internal_transfer"], opcode=0x178D4519
    )
    notified = path.get("notification_tx") is not None
    if notified:
        if (
            path.get("notification_body_agreement") is not True
            or not internal.forward_ton_atomic
        ):
            raise ValueError(
                "missing paired notification body evidence"
            )
        notice = decode_jetton_body(
            provider, path["notification"], opcode=0x7362D09C
        )
        if (
            internal.atomic,
            internal.sender,
            internal.query_id,
            internal.payload_kind,
            internal.memo,
        ) != (
            notice.atomic,
            notice.sender,
            notice.query_id,
            notice.payload_kind,
            notice.memo,
        ):
            raise ValueError(
                "Jetton internal/notification payload conflict"
            )
    elif (
        path.get("notification") is not None
        or internal.forward_ton_atomic != 0
    ):
        raise ValueError("missing required Jetton notification")
    if internal.atomic != obs.atomic or internal.sender != obs.source:
        raise ValueError("Jetton body/history conflict")
    if provider == "toncenter" and (
        unsigned_int(row.get("query_id")) != internal.query_id
        or unsigned_int(row.get("forward_ton_amount"))
        != internal.forward_ton_atomic
    ):
        raise ValueError(
            "TON Center history query/forward amount conflict"
        )
    return {
        "query_id": internal.query_id,
        "atomic": internal.atomic,
        "sender": internal.sender,
        "forward_ton_atomic": internal.forward_ton_atomic,
        "payload_kind": internal.payload_kind,
        "memo": internal.memo,
        "notified": notified,
    }


def _block_identity(
    block: dict[str, Any], *, provider: str
) -> tuple[int, str, int]:
    wc = block.get(
        "workchain_id" if provider == "tonapi" else "workchain"
    )
    shard = block.get("shard")
    if (
        type(wc) is not int
        or not isinstance(shard, str)
        or not re.fullmatch(r"[0-9a-fA-F]{16}", shard)
    ):
        raise ValueError("invalid block identity")
    return wc, shard.lower(), unsigned_int(block.get("seqno"))


def _network_block(block: dict[str, Any], network: str) -> None:
    expected = {"mainnet": -239, "testnet": -3}.get(network)
    if (
        expected is None
        or type(block.get("global_id")) is not int
        or block["global_id"] != expected
    ):
        raise ValueError("block network mismatch")


def _block_id_matches(
    value: object, identity: tuple[int, str, int]
) -> bool:
    wc, shard, seq = identity
    # Permit only exact serializations of independently supplied typed
    # block
    # fields; the textual representation alone does not establish
    # identity.
    return isinstance(value, str) and value.lower() in (
        f"({wc},{shard},{seq})",
        f"({wc},{seq},{shard})",
    )


def tonapi_masterchain_reference(
    block: dict[str, Any], *, network: str
) -> int:
    (
        'Reference is a lower bound for lookup, never inclusion '
        'evidence.'
    )
    _network_block(block, network)
    ref = block.get("master_ref")
    if not isinstance(ref, str):
        raise ValueError("missing masterchain reference")
    match = re.fullmatch(
        r"\(-1,(?:8000000000000000,([0-9]+)|([0-9]+),8000000000000000)\)",
        ref.lower(),
    )
    if not match:
        raise ValueError("invalid masterchain reference")
    seq = int(match.group(1) or match.group(2))
    if not seq:
        raise ValueError("invalid masterchain reference")
    return seq


def masterchain_head_seqno(
    provider: str, page: dict[str, Any], *, network: str
) -> int:
    head = page if provider == "tonapi" else page.get("last")
    if not isinstance(head, dict):
        raise ValueError("missing masterchain head")
    _network_block(head, network)
    wc, shard, seq = _block_identity(head, provider=provider)
    if wc != -1 or shard != "8000000000000000" or not seq:
        raise ValueError("invalid masterchain head")
    return seq


def tonapi_block_membership(
    tx: dict[str, Any],
    block: dict[str, Any],
    members: dict[str, Any],
    included: dict[str, Any],
    *,
    network: str,
) -> bool:
    (
        'Positive proof only: exact tx in exact block and exact block '
        'in MC interval.'
    )
    _network_block(block, network)
    identity = _block_identity(block, provider="tonapi")
    if not _block_id_matches(tx.get("block"), identity):
        raise ValueError("transaction block mismatch")
    root, file = (
        hash_bytes(block.get("root_hash")),
        hash_bytes(block.get("file_hash")),
    )
    txs = members.get("transactions")
    if not isinstance(txs, list):
        raise ValueError("missing block transactions")
    target = hash_bytes(tx.get("hash"))
    matched = [
        x
        for x in txs
        if isinstance(x, dict) and hash_bytes(x.get("hash")) == target
    ]
    if len(matched) != 1 or not _block_id_matches(
        matched[0].get("block"), identity
    ):
        raise ValueError("missing exact block transaction")
    if (
        unsigned_int(matched[0].get("lt")) != unsigned_int(tx.get("lt"))
        or unsigned_int(matched[0].get("utime"))
        != unsigned_int(tx.get("utime"))
        or _address(matched[0].get("account"))
        != _address(tx.get("account"))
    ):
        raise ValueError("block transaction evidence conflict")
    blocks = included.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("missing masterchain interval blocks")
    exact = []
    for item in blocks:
        if not isinstance(item, dict):
            raise ValueError("invalid interval block")
        if _block_identity(item, provider="tonapi") == identity:
            _network_block(item, network)
            if (
                hash_bytes(item.get("root_hash")) != root
                or hash_bytes(item.get("file_hash")) != file
            ):
                raise ValueError("conflicting shard block hash")
            exact.append(item)
    return len(exact) == 1


def toncenter_block_membership(
    tx: dict[str, Any],
    exact: dict[str, Any],
    blocks: dict[str, Any],
    *,
    network: str,
    head_seqno: int,
) -> int:
    seq = toncenter_finality_observation(exact, tx["hash"])
    row = exact["transactions"][0]
    if seq > head_seqno:
        raise ValueError("masterchain reference beyond indexed head")
    ref = row.get("block_ref")
    if not isinstance(ref, dict) or not isinstance(
        tx.get("block_ref"), dict
    ):
        raise ValueError("missing transaction block reference")
    identity = _block_identity(ref, provider="toncenter")
    if (
        _block_identity(tx["block_ref"], provider="toncenter")
        != identity
    ):
        raise ValueError("trace/exact block conflict")
    if (
        unsigned_int(row.get("lt")) != unsigned_int(tx.get("lt"))
        or unsigned_int(row.get("now")) != unsigned_int(tx.get("now"))
        or _address(row.get("account")) != _address(tx.get("account"))
    ):
        raise ValueError("trace/exact transaction conflict")
    values = blocks.get("blocks")
    if (
        not isinstance(values, list)
        or len(values) != 1
        or not isinstance(values[0], dict)
    ):
        raise ValueError("missing or ambiguous MC-filtered block")
    block = values[0]
    _network_block(block, network)
    if _block_identity(block, provider="toncenter") != identity:
        raise ValueError("MC-filtered block conflict")
    hash_bytes(block.get("root_hash"))
    hash_bytes(block.get("file_hash"))
    return seq


def historical_hash_candidates(
    source_hash: str, path: dict[str, Any] | None = None
) -> dict[str, str]:
    (
        'Map exact encoded aliases to the binary transaction they '
        'represent.\n\n    Only transaction hashes are accepted: never '
        'a message hash or trace ID.\n    No historical key is '
        'rewritten by this lookup.\n    '
    )
    from app.lib.ton_tx_hash import tx_hash_identity

    values = [source_hash]
    if path is not None:
        values.extend(
            path[field] for field in ("sender_tx", "receiver_tx")
        )
        if path.get("notification_tx") is not None:
            values.append(path["notification_tx"])
    result = {}
    for value in values:
        canonical = hash_bytes(value).hex()
        _, aliases, _ = tx_hash_identity(value)
        for alias in aliases:
            if hash_bytes(alias).hex() == canonical:
                result[alias] = canonical
    return result


def historical_hash_diagnostic(
    aliases: dict[str, str], found: list[tuple[str, str]]
) -> dict[str, Any]:
    matches = sorted(
        {
            (origin, value, aliases[value])
            for origin, value in found
            if value in aliases
        }
    )
    raw_keys = {key for _, key, _ in matches}
    tx_ids = {identity for _, _, identity in matches}
    if len(tx_ids) > 1 or len(raw_keys) > 1:
        status = "ambiguous_historical_keys"
    elif matches:
        status = "historical_key_found_requires_equivalence"
    else:
        status = "no_exact_historical_key_found"
    return {
        "status": status,
        "matches": [
            {
                "origin": origin,
                "stored_tx_hash": key,
                "binary_identity": identity,
            }
            for origin, key, identity in matches
        ],
        "settlement_allowed": False,
    }
