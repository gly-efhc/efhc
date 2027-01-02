(
    'Common read-only full-provider pass. No financial writes or '
    'coverage claims.'
)

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal

from app.domain.ton_provider_schedule import (
    Provider,
    ProviderPassBudget,
    ProviderProgress,
    ProviderScope,
    RequestAdmissionClosed,
)
from app.integrations.ton_sdk_evidence import (
    NativeObservation,
    TransferObservation,
    jetton_direction,
    jetton_notification_link,
    jetton_observation,
    jetton_payload_evidence,
    jetton_wallet_observation,
    masterchain_head_seqno,
    native_observation,
    native_trace_evidence,
    tonapi_block_membership,
    tonapi_masterchain_reference,
    toncenter_block_membership,
    toncenter_finality_observation,
    trace_transaction,
)
from app.integrations.ton_sdk_pagination import (
    ProviderScan,
    scan_tonapi,
    scan_toncenter,
)


@dataclass
class ProviderPass:
    provider: Provider
    scans: dict[str, ProviderScan] = field(default_factory=dict)
    observations: list[dict[str, Any]] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    masterchain: dict[str, Any] | None = None
    wallets: dict[str, dict[str, Any]] = field(default_factory=dict)
    admission_closed: bool = False
    progress_transitions: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    settlement_results: dict[str, int] | None = None
    isolated_windows: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    account_state_candidates: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    account_state_masterchain: dict[str, Any] | None = None
    provider_attested_windows: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )
    zero_operation_windows: dict[str, dict[str, Any]] = field(
        default_factory=dict
    )

    def diagnostic_payload(
        self,
        *,
        slot: int,
        network: str,
        wallet: str,
        runtime: bool = False,
    ) -> dict[str, Any]:
        (
            'JSON-safe public chain evidence; never a reconstructed '
            'settlement DTO.'
        )
        return {
            "kind": "sdk_runtime_pass"
            if runtime
            else "sdk_qualification_only",
            "provider": self.provider,
            "slot": slot,
            "network": network,
            "wallet": wallet,
            "coverage_proven": (
                set(self.progress_transitions) == {"native", "jetton"}
                and all(
                    x.get("coverage_proven") is True
                    for x in self.progress_transitions.values()
                )
            ),
            "settlement_allowed": False,
            "admission_closed": self.admission_closed,
            "progress_transitions": self.progress_transitions,
            (
                "settlement_results"
                if runtime
                else "isolated_settlement_results"
            ): self.settlement_results,
            "isolated_windows": self.isolated_windows,
            "account_state_candidates": self.account_state_candidates,
            "account_state_masterchain": self.account_state_masterchain,
            "provider_attested_windows": self.provider_attested_windows,
            "zero_operation_windows": self.zero_operation_windows,
            "scans": {
                cap: {
                    "exhausted": scan.exhausted,
                    "reason": scan.reason,
                    "next_before_lt": scan.next_before_lt,
                    "count": len(scan.records),
                }
                for cap, scan in self.scans.items()
            },
            "observations": [
                {
                    k: item[k]
                    for k in (
                        "capability",
                        "raw",
                        "reason",
                        "memo",
                        "masterchain_seqno",
                        "trace_transaction",
                        "jetton_path",
                        "block_membership",
                        "asset",
                        "nondeposit_class",
                        "historical_identity",
                        "path_finality",
                        "native_payload_class",
                        "jetton_payload",
                        "accounted_readback",
                        "accounted_without_claim",
                        "receiver_utime",
                        "transfer_direction",
                        "outgoing_messages",
                        "outgoing_evidence_error",
                        "durable_disposition",
                        "reference_resolution",
                        "exact_external_command",
                        "outgoing_sender_tx",
                    )
                    if k in item
                }
                for item in self.observations
            ],
            "errors": self.errors,
            "masterchain": self.masterchain,
            "wallets": self.wallets,
        }

    @property
    def complete_scan(self) -> bool:
        # Endpoint exhaustion alone is not coverage or a qualified
        # payment.
        return (
            len(self.scans) == 2
            and all(s.exhausted for s in self.scans.values())
            and not self.errors
            and not self.admission_closed
        )


def _trace_candidates(provider, capability, records, wallet):
    from app.integrations.ton_sdk_evidence import (
        hash_bytes, nondeposit_external_command,
    )

    hashes = []
    for row in records:
        try:
            if capability == "native":
                if nondeposit_external_command(
                    provider, row, account=wallet
                ) is not None:
                    continue
                obs = native_observation(
                    provider, row, expected_account=wallet
                )
            else:
                obs = jetton_observation(provider, row)
                if jetton_direction(obs, owner=wallet) == "self_transfer":
                    continue
            hashes.append(hash_bytes(obs.source_hash).hex())
        except Exception:
            # Preserve row-specific diagnostics in the ordinary loop.
            continue
    return list(dict.fromkeys(hashes))


def _trace_groups(hashes: list[str]) -> dict[str, tuple[str, ...]]:
    # A response can contain 1000 traces, but encoded GET hash filters
    # are much larger than history page parameters. Bound URI size,
    # not the number of records received or processed.
    from base64 import b64encode
    from urllib.parse import urlencode

    groups: dict[str, tuple[str, ...]] = {}
    chunk: list[str] = []
    size = 0
    for identity in hashes:
        encoded = b64encode(bytes.fromhex(identity)).decode("ascii")
        entry_size = len(urlencode({"tx_hash": encoded})) + 1
        if chunk and size + entry_size > 7000:
            group = tuple(chunk)
            groups.update((key, group) for key in group)
            chunk = []
            size = 0
        chunk.append(identity)
        size += entry_size
    if chunk:
        group = tuple(chunk)
        groups.update((key, group) for key in group)
    return groups


def _batch_filter_unsupported(exc: Exception) -> bool:
    status = getattr(exc, "status", None)
    if status is None:
        status = getattr(exc, "status_code", None)
    return type(status) is int and status in (400, 404, 405, 422)


def _map_complete_traces(page, requested: set[str]):
    from app.integrations.ton_sdk_evidence import trace_transactions

    traces = page.get("traces")
    if not isinstance(traces, list) or len(traces) >= 1000:
        # A saturated page can hide further conflicting traces.
        raise ValueError("incomplete trace batch")
    mapped = {}
    for trace in traces:
        single = {"traces": [trace]}
        members = trace_transactions("toncenter", single)
        for identity in members:
            key = identity.hex()
            if key not in requested:
                continue
            if key in mapped:
                raise ValueError("ambiguous trace batch member")
            mapped[key] = single
    return mapped


class _TraceEvidenceReader:
    def __init__(self, reader, admitted, provider):
        self.reader = reader
        self.admitted = admitted
        self.provider = provider
        self.groups: dict[str, tuple[str, ...]] = {}
        self.attempted: set[tuple[str, ...]] = set()
        self.cache: dict[str, Any] = {}

    def add_candidates(self, hashes: list[str]) -> None:
        self.groups = _trace_groups(hashes)

    async def get(self, source_hash: str):
        from app.integrations.ton_sdk_evidence import (
            hash_bytes, trace_transactions,
        )

        key = hash_bytes(source_hash).hex()
        if key in self.cache:
            return self.cache[key]
        group = self.groups.get(key)
        batch = getattr(type(self.reader), "traces_by_transactions", None)
        if (
            self.provider == "toncenter" and batch is not None
            and group is not None and group not in self.attempted
            and len(group) > 1
        ):
            self.attempted.add(group)
            try:
                page = await self.admitted(
                    self.reader.traces_by_transactions, list(group)
                )
            except Exception as exc:
                if not _batch_filter_unsupported(exc):
                    raise
            else:
                try:
                    self.cache.update(
                        _map_complete_traces(page, set(group))
                    )
                except (AttributeError, ValueError, TypeError, KeyError):
                    # A malformed or saturated bulk response grants no
                    # evidence; retain the exact singleton path.
                    pass
            if key in self.cache:
                return self.cache[key]
        page = await self.admitted(
            self.reader.trace_by_transaction, source_hash
        )
        # Same trace may contain more than one relevant transaction.
        # Its members are mapped only after the existing validator
        # accepts the structure and the exact requested hash is present.
        members = trace_transactions(self.provider, page)
        if bytes.fromhex(key) not in members:
            raise ValueError("requested transaction absent from trace")
        for identity in members:
            self.cache.setdefault(identity.hex(), page)
        return page


async def run_provider_pass(
    reader: Any,
    *,
    provider: Provider,
    network: Literal["mainnet", "testnet"],
    wallet: str,
    masters: dict[str, str],
    progress: dict[str, ProviderProgress],
    limit: int,
    max_pages: int,
    budget: ProviderPassBudget | None = None,
    capabilities: tuple[Literal["native", "jetton"], ...] = (
        "native", "jetton"
    ),
    incoming_filter: Callable[
        [NativeObservation | TransferObservation], bool
    ] | None = None,
    confirm_empty_after_budget: bool = False,
) -> ProviderPass:
    (
        'Both providers perform the same functional sequence in one '
        'invocation.\n\n    Fetch native history, all Jetton history '
        '(including EFHC/USDT), wallet\n    evidence, trace per '
        'discovered transaction, MEMO and available finality\n    '
        'evidence. Keep raw rows and explicit errors; no financial DTO '
        'is emitted.\n    The caller owns durable storage, guard, full '
        'coverage and lifecycle.\n    '
    )
    result = ProviderPass(provider)
    finality_cache: dict[str, int] = {}
    block_evidence: dict[tuple[str, ...], Any] = {}
    notifications: dict[str, tuple[dict[str, Any], int] | None] = {}
    wallet_addresses: dict[str, str] = {}
    counterparty_wallets: dict[tuple[str, str], str] = {}
    budget = budget or ProviderPassBudget.start()

    async def admitted(call, *args, **kwargs):
        budget.require_admission()
        return await call(*args, **kwargs)

    trace_evidence = _TraceEvidenceReader(reader, admitted, provider)

    for capability in capabilities:
        scope = ProviderScope(network, provider, wallet, capability)
        progress[capability].validate(scope)
    try:
        result.masterchain = await admitted(reader.masterchain_head)
    except RequestAdmissionClosed:
        result.admission_closed = True
        return result
    except Exception as exc:
        result.errors["masterchain"] = type(exc).__name__
    for asset, master in masters.items():
        try:
            page = await admitted(reader.jetton_wallet, wallet, master)
            result.wallets[asset] = page
            wallet_addresses[asset] = jetton_wallet_observation(
                provider, page, owner=wallet, master=master
            )
        except RequestAdmissionClosed:
            result.admission_closed = True
            return result
        except Exception as exc:
            result.errors[f"wallet:{asset}"] = type(exc).__name__
    for capability in capabilities:
        state = progress[capability]
        fetch = partial(
            admitted,
            reader.jetton_page
            if capability == "jetton"
            else reader.native_page,
            wallet,
        )
        try:
            if provider == "tonapi":
                scan = await scan_tonapi(
                    fetch,
                    jetton=capability == "jetton",
                    since_utime=state.window_start,
                    limit=limit,
                    max_pages=max_pages,
                    resume_before_lt=state.before_lt,
                    confirm_empty_after_budget=(
                        confirm_empty_after_budget
                    ),
                    end_utime=state.window_end,
                )
            else:
                scan = await scan_toncenter(
                    fetch,
                    jetton=capability == "jetton",
                    start_utime=state.window_start,
                    end_utime=state.window_end,
                    limit=limit,
                    max_pages=max_pages,
                    resume_before_lt=state.before_lt,
                    confirm_empty_after_budget=(
                        confirm_empty_after_budget
                    ),
                )
            result.scans[capability] = scan
            if scan.reason == "admission_cutoff":
                result.admission_closed = True
        except RequestAdmissionClosed:
            result.admission_closed = True
            break
        except Exception as exc:
            result.errors[capability] = type(exc).__name__
            continue
        if incoming_filter is None and provider == "toncenter":
            trace_evidence.add_candidates(_trace_candidates(
                provider, capability, scan.records, wallet
            ))
        for row in scan.records:
            item: dict[str, Any] = {
                "capability": capability,
                "raw": row,
                "qualified": False,
            }
            result.observations.append(item)
            if not budget.admission_open:
                result.admission_closed = True
                item["reason"] = "admission_cutoff"
                continue
            try:
                if capability == "native":
                    from app.integrations.ton_sdk_evidence import (
                        external_command_outgoing_evidence,
                        hash_bytes,
                        nondeposit_external_command,
                    )

                    classification = nondeposit_external_command(
                        provider, row, account=wallet
                    )
                    if classification is not None:
                        if incoming_filter is not None:
                            continue
                        head = masterchain_head_seqno(
                            provider,
                            result.masterchain or {},
                            network=network,
                        )
                        source_hash = row["hash"]
                        canonical = hash_bytes(source_hash).hex()
                        if canonical not in finality_cache:
                            finality_cache[
                                canonical
                            ] = await _finality_for_transaction(
                                admitted,
                                reader,
                                provider,
                                network,
                                head,
                                row,
                                source_hash,
                                block_evidence=block_evidence,
                            )
                        item["masterchain_seqno"] = finality_cache[
                            canonical
                        ]
                        item["block_membership"] = True
                        item["nondeposit_class"] = classification
                        item["reason"] = (
                            "nondeposit_evidence_requires_durable_disposition"
                        )
                        # Do not treat an external command as proof of
                        # delivery or
                        # infer absence of outgoing transfers from a
                        # missing list.
                        try:
                            exact = await admitted(
                                reader.exact_transaction, source_hash
                            )
                            outgoing = (
                                external_command_outgoing_evidence(
                                    provider, row, exact, account=wallet
                                )
                            )
                            item["outgoing_messages"] = list(outgoing)
                            # Keep exact source evidence for both empty
                            # and linked payout commands.
                            item["exact_external_command"] = exact
                            if outgoing:
                                item["transfer_direction"] = "outgoing"
                                item["reason"] = (
                                    "outgoing_evidence_requires_durable_disposition"
                                )
                        except RequestAdmissionClosed:
                            raise
                        except Exception as exc:
                            item["outgoing_evidence_error"] = type(
                                exc
                            ).__name__
                        continue
                obs = (
                    jetton_observation(provider, row)
                    if capability == "jetton"
                    else native_observation(
                        provider, row, expected_account=wallet
                    )
                )
                direction = "incoming"
                if isinstance(obs, TransferObservation):
                    direction = jetton_direction(obs, owner=wallet)
                    item["transfer_direction"] = direction
                    if direction == "self_transfer":
                        item["reason"] = (
                            "self_transfer_requires_separate_disposition"
                        )
                        continue
                if incoming_filter is not None and (
                    direction != "incoming" or not incoming_filter(obs)
                ):
                    continue
                # Outgoing evidence must never enter the incoming
                # financial readback.
                if direction == "incoming":
                    item["observation"] = obs
                trace = await trace_evidence.get(obs.source_hash)
                tx = trace_transaction(provider, trace, obs.source_hash)
                item["trace_transaction"] = tx
                if isinstance(obs, NativeObservation):
                    item["native_payload_class"], item["memo"] = (
                        native_trace_evidence(
                            provider, obs, tx, expected_account=wallet
                        )
                    )
                if isinstance(obs, TransferObservation):
                    assets = [
                        name
                        for name, master in masters.items()
                        if ProviderScope(
                            network, provider, master, "jetton"
                        ).wallet
                        == obs.master
                    ]
                    if len(assets) != 1:
                        raise ValueError(
                            "unconfigured or ambiguous Jetton master"
                        )
                    asset = assets[0]
                    local_wallet = wallet_addresses.get(asset)
                    if local_wallet is None:
                        raise ValueError(
                            "missing local Jetton wallet evidence"
                        )
                    counterparty = (
                        obs.source
                        if direction == "incoming"
                        else obs.destination
                    )
                    wallet_key = (counterparty, obs.master)
                    counterparty_wallet = counterparty_wallets.get(
                        wallet_key
                    )
                    if counterparty_wallet is None:
                        counterparty_lookup = await admitted(
                            reader.jetton_wallet, counterparty, obs.master
                        )
                        counterparty_wallet = jetton_wallet_observation(
                            provider,
                            counterparty_lookup,
                            owner=counterparty,
                            master=obs.master,
                        )
                        counterparty_wallets[wallet_key] = (
                            counterparty_wallet
                        )
                    if direction == "incoming":
                        sender_wallet, receiver_wallet = (
                            counterparty_wallet,
                            local_wallet,
                        )
                    else:
                        sender_wallet, receiver_wallet = (
                            local_wallet,
                            counterparty_wallet,
                        )
                    item["asset"] = asset
                    if provider == "tonapi":
                        trace = await hydrate_tonapi_jetton_trace(
                            admitted,
                            reader,
                            trace,
                            wallets={sender_wallet, receiver_wallet},
                        )
                    item["jetton_path"] = jetton_notification_link(
                        provider,
                        row,
                        trace,
                        recipient=obs.destination,
                        recipient_jetton_wallet=receiver_wallet,
                        sender_jetton_wallet=sender_wallet,
                    )
                    item["jetton_payload"] = jetton_payload_evidence(
                        provider, row, item["jetton_path"]
                    )
                    item["memo"] = item["jetton_payload"]["memo"]
                    if direction == "outgoing":
                        item["outgoing_sender_tx"] = trace_transaction(
                            provider,
                            trace,
                            item["jetton_path"]["sender_tx"],
                        )
                # Both the sender and receiver Jetton wallet
                # transactions and
                # the linked notification need their own positive MC
                # evidence.
                hashes = [obs.source_hash]
                if capability == "jetton":
                    hashes.extend(
                        item["jetton_path"][key]
                        for key in (
                            "sender_tx",
                            "receiver_tx",
                            "notification_tx",
                        )
                        if item["jetton_path"][key] is not None
                    )
                path_finality: dict[str, int] = {}
                item["path_finality"] = path_finality
                path_transactions: dict[str, Any] = {}
                item["path_transactions"] = path_transactions
                from app.integrations.ton_sdk_evidence import hash_bytes

                head = masterchain_head_seqno(
                    provider, result.masterchain or {}, network=network
                )
                for source_hash in hashes:
                    canonical = hash_bytes(source_hash).hex()
                    if canonical in path_finality:
                        continue
                    proof_tx = trace_transaction(
                        provider, trace, source_hash
                    )
                    path_transactions[canonical] = proof_tx
                    if canonical not in finality_cache:
                        finality_cache[
                            canonical
                        ] = await _finality_for_transaction(
                            admitted,
                            reader,
                            provider,
                            network,
                            head,
                            proof_tx,
                            source_hash,
                            block_evidence=block_evidence,
                        )
                    path_finality[canonical] = finality_cache[canonical]
                item["masterchain_seqno"] = path_finality[
                    obs.hash_binary.hex()
                ]
                if capability == "jetton" and direction == "incoming":
                    path = item["jetton_path"]
                    from app.integrations.ton_sdk_pagination import (
                        unsigned_int,
                    )

                    receiver_tx = trace_transaction(
                        provider, trace, path["receiver_tx"]
                    )
                    receiver_utime = unsigned_int(
                        receiver_tx[
                            "utime" if provider == "tonapi" else "now"
                        ]
                    )
                    if not obs.utime <= receiver_utime:
                        raise ValueError(
                            
                                'Jetton receiver predates the indexed '
                                'transaction'
                            
                        )
                    item["receiver_utime"] = receiver_utime
                    notice = path["notification_tx"]
                    if (
                        notice is not None
                        and path["notification_body_agreement"] is True
                    ):
                        if notice in notifications:
                            notifications[notice] = None
                        else:
                            notifications[notice] = (
                                trace_transaction(
                                    provider, trace, notice
                                ),
                                path_finality[notice],
                            )
                item["block_membership"] = True
                # The source transaction is not necessarily the receiver
                # wallet
                # transaction. Full path finality, payload and
                # historical identity
                # are separate gates; never settle on these
                # observations.
                item["reason"] = (
                    "outgoing_evidence_requires_durable_disposition"
                    if direction == "outgoing"
                    else "settlement_evidence_not_qualified"
                )
            except RequestAdmissionClosed:
                result.admission_closed = True
                item["reason"] = "admission_cutoff"
            except Exception as exc:
                item["reason"] = type(exc).__name__
        if result.admission_closed or not budget.admission_open:
            result.admission_closed = True
            break
    _classify_linked_jetton_notifications(result, wallet, notifications)
    return result


def attested_settlement_observations(
    result: ProviderPass,
    *,
    receiver_hash: str | None = None,
) -> list[dict[str, Any]]:
    (
        'Select incoming observations matched by a complete '
        'account-window comparison.'
    )
    from app.integrations.ton_sdk_evidence import (
        NativeObservation,
        TransferObservation,
    )

    windows = result.provider_attested_windows
    if result.admission_closed or set(windows) != {
        "native",
        "EFHC",
        "USDT",
    }:
        return []
    if any(
        window["provider"] != result.provider
        for window in windows.values()
    ):
        return []
    matched = {
        asset: set(window["matched"]) - set(window["unresolved"])
        for asset, window in windows.items()
    }

    eligible = []
    for item in result.observations:
        obs = item.get("observation")
        if (
            not isinstance(
                obs, (NativeObservation, TransferObservation)
            )
            or obs.provider != result.provider
            or item.get("block_membership") is not True
            or item.get("nondeposit_class") is not None
        ):
            continue
        if (
            isinstance(obs, NativeObservation)
            and item.get("capability") == "native"
        ):
            identity = obs.hash_binary.hex()
            if (
                item.get("native_payload_class")
                == "text_comment_candidate"
                and obs.destination == windows["native"]["account"]
                and identity in matched["native"]
                and (receiver_hash is None or identity == receiver_hash)
            ):
                eligible.append(item)
        elif (
            isinstance(obs, TransferObservation)
            and item.get("capability") == "jetton"
        ):
            asset, path = item.get("asset"), item.get("jetton_path")
            if (
                asset in ("EFHC", "USDT")
                and item.get("transfer_direction") == "incoming"
                and isinstance(path, dict)
                and path.get("recipient_wallet")
                == windows[asset]["account"]
                and path.get("receiver_tx") in matched[asset]
                and (
                    receiver_hash is None
                    or path.get("receiver_tx") == receiver_hash
                )
            ):
                eligible.append(item)
    return eligible


async def resolve_exact_incoming(
    reader,
    *,
    provider: Provider,
    network: str,
    wallet: str,
    masters: dict[str, str],
    tx_hash: str,
    budget: ProviderPassBudget,
    jetton_only: bool = False,
):
    (
        'Prove one receiver directly; no history paging or sender/hash '
        'substitution.'
    )
    from decimal import Decimal

    from app.contracts.ton_watcher_contract import TonAPIEvent
    from app.integrations.ton_jetton_body import decode_jetton_body
    from app.integrations.ton_sdk_evidence import (
        JettonWalletNotIndexed,
        _address,
        _message_body_agreement,
        _successful_jetton_tx,
        hash_bytes,
    )
    from app.integrations.ton_sdk_pagination import unsigned_int

    async def admitted(call, *args):
        budget.require_admission()
        return await call(*args)

    identity = hash_bytes(tx_hash)
    wallet = _address(wallet)
    try:
        exact = await admitted(reader.exact_transaction, tx_hash)
    except Exception as exc:
        if (
            getattr(exc, "status", None) == 404
            or getattr(exc, "status_code", None) == 404
        ):
            return None
        raise
    if provider == "toncenter":
        if exact.get("transactions") == []:
            return None
        toncenter_finality_observation(exact, tx_hash)
        exact = exact["transactions"][0]
    if hash_bytes(exact.get("hash")) != identity:
        raise ValueError("exact receiver hash conflict")

    receiver = _address(exact.get("account"))
    if receiver == wallet:
        if jetton_only:
            return None
        obs = native_observation(
            provider, exact, expected_account=wallet
        )
        kind, memo = native_trace_evidence(
            provider, obs, exact, expected_account=wallet
        )
        if kind != "text_comment_candidate" or memo is None:
            return None
        tip = await admitted(reader.masterchain_head)
        await _finality_for_transaction(
            admitted,
            reader,
            provider,
            network,
            masterchain_head_seqno(provider, tip, network=network),
            exact,
            tx_hash,
        )
        return TonAPIEvent(
            tx_hash,
            obs.source,
            wallet,
            Decimal(obs.atomic).scaleb(-9),
            memo,
            obs.utime,
        )

    # The receiver account must be exactly one configured Jetton wallet
    # for
    # this owner. A matching transfer notification on another account is
    # not a receipt.
    matching_masters = []
    for master in masters.values():
        try:
            page = await admitted(reader.jetton_wallet, wallet, master)
            indexed = jetton_wallet_observation(
                provider, page, owner=wallet, master=master
            )
        except JettonWalletNotIndexed:
            continue
        except Exception as exc:
            if (
                getattr(exc, "status", None) != 404
                and getattr(exc, "status_code", None) != 404
            ):
                raise
            continue
        if indexed == receiver:
            matching_masters.append(master)
    if len(matching_masters) != 1:
        return None
    master = _address(matching_masters[0])
    _successful_jetton_tx(provider, exact)
    incoming = exact["in_msg"]
    if (
        incoming.get("bounced") is not False
        or _address(incoming.get("destination")) != receiver
    ):
        raise ValueError("unqualified Jetton receiver message")
    body = decode_jetton_body(provider, incoming, opcode=0x178D4519)
    if (
        body.payload_kind not in {"text", "empty"}
        or body.sender == wallet
    ):
        return None
    sender_wallet = jetton_wallet_observation(
        provider,
        await admitted(reader.jetton_wallet, body.sender, master),
        owner=body.sender,
        master=master,
    )
    if (
        _address(incoming.get("source")) != sender_wallet
        or sender_wallet == receiver
    ):
        raise ValueError("Jetton sender-wallet binding conflict")

    trace = await admitted(reader.trace_by_transaction, tx_hash)
    if provider == "tonapi":
        trace = await hydrate_tonapi_jetton_trace(
            admitted, reader, trace, wallets={sender_wallet, receiver}
        )
    tx = trace_transaction(provider, trace, tx_hash)
    stamp = "utime" if provider == "tonapi" else "now"
    if (
        _address(tx.get("account")) != receiver
        or unsigned_int(tx[stamp]) != unsigned_int(exact[stamp])
        or unsigned_int(tx["lt"]) != unsigned_int(exact["lt"])
        or hash_bytes(tx["in_msg"]["hash"])
        != hash_bytes(incoming["hash"])
        or not _message_body_agreement(provider, tx["in_msg"], incoming)
    ):
        raise ValueError("Jetton exact receiver/trace conflict")
    # Use the existing path and payload validators, supplying the
    # identity of
    # the exact receiver rather than a provider's history index alias.
    row = {
        "transaction_hash": tx_hash,
        "amount": body.atomic,
        "source": body.sender,
        "destination": wallet,
    }
    if provider == "tonapi":
        row.update(
            jetton={"address": master},
            lt=exact["lt"],
            utime=exact[stamp],
        )
    else:
        row.update(
            jetton_master=master,
            transaction_lt=exact["lt"],
            transaction_now=exact[stamp],
            transaction_aborted=False,
            source_wallet=sender_wallet,
            query_id=body.query_id,
            forward_ton_amount=body.forward_ton_atomic,
        )
    path = jetton_notification_link(
        provider,
        row,
        trace,
        recipient=wallet,
        recipient_jetton_wallet=receiver,
        sender_jetton_wallet=sender_wallet,
    )
    payload = jetton_payload_evidence(provider, row, path)
    if path["receiver_tx"] != identity.hex():
        raise ValueError("Jetton receiver identity conflict")
    tip = await admitted(reader.masterchain_head)
    head = masterchain_head_seqno(provider, tip, network=network)
    block_evidence: dict[tuple[str, ...], Any] = {}
    for key in ("sender_tx", "receiver_tx", "notification_tx"):
        member = path[key]
        if member is not None:
            evidence = (
                exact
                if key == "receiver_tx"
                else trace_transaction(provider, trace, member)
            )
            await _finality_for_transaction(
                admitted,
                reader,
                provider,
                network,
                head,
                evidence,
                member,
                block_evidence=block_evidence,
            )
    return TonAPIEvent(
        tx_hash,
        body.sender,
        wallet,
        Decimal(0),
        payload["memo"] or "",
        unsigned_int(exact[stamp]),
        "JETTON",
        master,
        Decimal(body.atomic),
    )


async def resolve_settlement_references(
    reader,
    result: ProviderPass,
    *,
    wallet: str,
    masters: dict[str, str],
    budget: ProviderPassBudget,
    observations: list[dict[str, Any]] | None = None,
):
    (
        'Independently refetch payment evidence through this '
        "provider's SDK.\n\n    Discovery selects a transaction; the "
        'exact endpoint supplies the reference.\n    The caller can '
        'restrict reference lookup to chain-matched observations.\n    '
        'No other provider, legacy HTTP, database write or coverage '
        'promotion here.\n    A missing/conflicting reference remains '
        'unresolved for a later pass.\n    '
    )
    from decimal import Decimal

    from app.contracts.ton_watcher_contract import TonAPIEvent
    from app.integrations.ton_jetton_body import decode_jetton_body
    from app.integrations.ton_sdk_evidence import (
        NativeObservation,
        TransferObservation,
        _address,
        _message_body_agreement,
        _successful_jetton_tx,
        hash_bytes,
    )
    from app.integrations.ton_sdk_pagination import unsigned_int
    from app.lib.ton_address import canonicalize_ton_address

    provider = result.provider
    wallet = canonicalize_ton_address(wallet)
    masters = {
        name: canonicalize_ton_address(master)
        for name, master in masters.items()
    }
    references = []
    # Independent readback cache: never share discovery evidence itself
    # between collection and the settlement-reference verification.
    block_evidence: dict[tuple[str, ...], Any] = {}
    verified_wallets: dict[tuple[str, str], str] = {}

    async def admitted(call, *args):
        budget.require_admission()
        return await call(*args)

    async def exact(identity, hint=None):
        if provider == "toncenter" and isinstance(hint, dict):
            page = await _center_exact_in_block(
                admitted, reader, hint, identity, "mainnet", block_evidence,
            )
        else:
            page = await admitted(reader.exact_transaction, identity)
        if provider == "toncenter":
            toncenter_finality_observation(page, identity)
            page = page["transactions"][0]
        if not isinstance(page, dict) or hash_bytes(
            page.get("hash")
        ) != hash_bytes(identity):
            raise ValueError("exact transaction identity conflict")
        return page

    async def verified_wallet(owner, master):
        key = (owner, master)
        address = verified_wallets.get(key)
        if address is None:
            address = jetton_wallet_observation(
                provider,
                await admitted(reader.jetton_wallet, owner, master),
                owner=owner,
                master=master,
            )
            verified_wallets[key] = address
        return address

    for item in (
        result.observations if observations is None else observations
    ):
        obs = item.get("observation")
        if (
            not isinstance(
                obs, (NativeObservation, TransferObservation)
            )
            or obs.provider != provider
            or obs.destination != wallet
            or item.get("block_membership") is not True
            or item.get("nondeposit_class") is not None
            or item.get("transfer_direction")
            in {"outgoing", "self_transfer"}
        ):
            continue
        try:
            if isinstance(obs, NativeObservation):
                if (
                    item.get("native_payload_class")
                    != "text_comment_candidate"
                ):
                    continue
                row = await exact(
                    obs.source_hash, item.get("trace_transaction")
                )
                independent = native_observation(
                    provider, row, expected_account=wallet
                )
                kind, memo = native_trace_evidence(
                    provider, obs, row, expected_account=wallet
                )
                if (
                    kind != "text_comment_candidate"
                    or memo is None
                    or memo != item.get("memo")
                ):
                    raise ValueError("native exact MEMO conflict")
                amount = Decimal(independent.atomic).scaleb(-9)
                reference = TonAPIEvent(
                    independent.hash_binary.hex(),
                    independent.source,
                    independent.destination,
                    amount,
                    memo,
                    independent.utime,
                )
            else:
                path = item["jetton_path"]
                if (
                    item.get("transfer_direction") != "incoming"
                    or item.get("asset") not in {"EFHC", "USDT"}
                    or masters.get(item["asset"]) != obs.master
                ):
                    raise ValueError(
                        "unqualified Jetton asset/direction"
                    )
                receiver = hash_bytes(path["receiver_tx"]).hex()
                sender = hash_bytes(path["sender_tx"]).hex()
                if (
                    obs.hash_binary.hex() not in (receiver, sender)
                    or receiver == sender
                    or (
                        provider == "tonapi"
                        and obs.hash_binary.hex() != receiver
                    )
                ):
                    raise ValueError(
                        "unqualified Jetton source identity"
                    )
                hints = item.get("path_transactions", {})
                recv = await exact(receiver, hints.get(receiver))
                send = await exact(sender, hints.get(sender))
                _successful_jetton_tx(provider, recv)
                _successful_jetton_tx(provider, send)
                incoming = recv["in_msg"]
                message_id = hash_bytes(incoming["hash"])
                if message_id != hash_bytes(path["internal_message"]):
                    raise ValueError(
                        "exact internal message identity conflict"
                    )
                outgoing = [
                    msg
                    for msg in send["out_msgs"]
                    if hash_bytes(msg.get("hash")) == message_id
                ]
                if (
                    len(outgoing) != 1
                    or incoming.get("bounced") is not False
                    or outgoing[0].get("bounced") is not False
                    or not _message_body_agreement(
                        provider, outgoing[0], incoming
                    )
                    or not _message_body_agreement(
                        provider, path["internal_transfer"], incoming
                    )
                ):
                    raise ValueError("exact internal body conflict")
                body = decode_jetton_body(
                    provider, incoming, opcode=0x178D4519
                )
                if (
                    body.payload_kind not in {"text", "empty"}
                    or body.sender != obs.source
                ):
                    raise ValueError("exact Jetton payload conflict")
                recipient_wallet = await verified_wallet(
                    wallet, obs.master
                )
                sender_wallet = await verified_wallet(
                    body.sender, obs.master
                )
                if (
                    recipient_wallet != path["recipient_wallet"]
                    or sender_wallet != path["sender_wallet"]
                    or _address(recv["account"]) != recipient_wallet
                    or _address(send["account"]) != sender_wallet
                    or any(
                        _address(msg["source"]) != sender_wallet
                        or _address(msg["destination"])
                        != recipient_wallet
                        for msg in (incoming, outgoing[0])
                    )
                ):
                    raise ValueError("exact Jetton wallet conflict")
                stamp = "utime" if provider == "tonapi" else "now"
                utime = unsigned_int(recv[stamp])
                # A TON Center sender row may predate its receiving
                # transaction.
                # Only the positively proven receiver supplies
                # settlement time.
                if (
                    utime != item.get("receiver_utime", obs.utime)
                    or utime < obs.utime
                ):
                    raise ValueError(
                        "exact Jetton receiver time conflict"
                    )
                payload = item["jetton_payload"]
                if (
                    body.atomic != obs.atomic
                    or body.memo != payload.get("memo")
                    or body.payload_kind != payload.get("payload_kind")
                    or body.query_id != payload.get("query_id")
                    or body.forward_ton_atomic
                    != payload.get("forward_ton_atomic")
                ):
                    raise ValueError(
                        "exact Jetton history/body conflict"
                    )
                reference = TonAPIEvent(
                    receiver,
                    body.sender,
                    wallet,
                    Decimal(0),
                    body.memo if body.memo is not None else "",
                    utime,
                    "JETTON",
                    obs.master,
                    Decimal(body.atomic),
                )
            if reference not in references:
                references.append(reference)
            item["reference_resolution"] = "resolved"
        except RequestAdmissionClosed:
            result.admission_closed = True
            item["reference_resolution"] = "admission_cutoff"
            break
        except Exception as exc:
            item["reference_resolution"] = type(exc).__name__
    return tuple(references)


def _classify_linked_jetton_notifications(
    result: ProviderPass,
    wallet: str,
    notifications: dict[str, tuple[dict[str, Any], int] | None],
) -> None:
    (
        'Join native history to a verified Jetton notification, even '
        'if compute skipped.'
    )
    from app.integrations.ton_sdk_evidence import (
        _address,
        _message_body_agreement,
        _opcode,
        hash_bytes,
    )
    from app.integrations.ton_sdk_pagination import unsigned_int

    if not notifications:
        return
    account = _address(wallet)
    provider = result.provider
    time_key = "utime" if provider == "tonapi" else "now"

    def identity(row: dict[str, Any]) -> tuple:
        message = row["in_msg"]
        if (
            _address(row["account"]) != account
            or _address(message["destination"]) != account
            or message["bounced"] is not False
            or _opcode(provider, message) != 0x7362D09C
        ):
            raise ValueError("invalid Jetton notification")
        return (
            hash_bytes(row["hash"]),
            unsigned_int(row["lt"]),
            unsigned_int(row[time_key]),
            hash_bytes(message["hash"]),
            _address(message["source"]),
            unsigned_int(message["value"]),
        )

    for item in result.observations:
        if item["capability"] != "native":
            continue
        row = item["raw"]
        try:
            key = hash_bytes(row["hash"]).hex()
            witness = notifications.get(key)
            if witness is None:
                continue
            trace_row, seqno = witness
            if identity(row) != identity(
                trace_row
            ) or not _message_body_agreement(
                provider,
                row["in_msg"],
                trace_row["in_msg"],
            ):
                continue
        except (KeyError, TypeError, ValueError):
            continue
        item.update(
            block_membership=True,
            masterchain_seqno=seqno,
            path_finality={key: seqno},
            native_payload_class="jetton_protocol_value",
            nondeposit_class="jetton_protocol_value",
            reason="nondeposit_evidence_requires_durable_disposition",
        )


async def hydrate_tonapi_jetton_trace(
    admitted, reader, trace, *, wallets: set[str]
):
    (
        'TonAPI trace may omit all outbound messages despite '
        'successful actions.\n\n    Obtain the exact transaction '
        'independently; never reconstruct an outgoing\n    message '
        'from the child inbound message. Retain strict comparison of '
        'the\n    trace transaction and exact transaction. A '
        'conflicting response fails closed.\n    '
    )
    from copy import deepcopy

    from app.integrations.ton_sdk_evidence import (
        hash_bytes,
        trace_transactions,
    )
    from app.integrations.ton_sdk_pagination import unsigned_int
    from app.lib.ton_address import canonicalize_ton_address

    trace_transactions("tonapi", trace)
    result = deepcopy(trace)
    pending = [result]
    while pending:
        node = pending.pop()
        tx = node["transaction"]
        account = tx.get("account")
        address = (
            account.get("address")
            if isinstance(account, dict)
            else account
        )
        if canonicalize_ton_address(address) in wallets:
            messages = tx.get("out_msgs")
            action = tx.get("action_phase")
            count = (
                action.get("total_actions")
                if isinstance(action, dict)
                else None
            )
            if (
                messages == []
                and count is not None
                and unsigned_int(count) > 0
            ):
                exact = await admitted(
                    reader.exact_transaction, tx["hash"]
                )
                if not isinstance(exact, dict) or hash_bytes(
                    exact.get("hash")
                ) != hash_bytes(tx["hash"]):
                    raise ValueError(
                        "TonAPI exact transaction identity conflict"
                    )
                if any(
                    exact.get(key) != value
                    for key, value in tx.items()
                    if key != "out_msgs"
                ):
                    raise ValueError(
                        "TonAPI exact transaction evidence conflict"
                    )
                if (
                    not isinstance(exact.get("out_msgs"), list)
                    or not exact["out_msgs"]
                ):
                    raise ValueError(
                        "TonAPI outbound messages still unavailable"
                    )
                node["transaction"] = exact
        pending.extend(node.get("children") or [])
    return result


async def _center_exact_in_block(
    admitted, reader, tx, source_hash, network, block_evidence,
):
    from app.integrations.ton_sdk_evidence import (
        _address, _block_identity, hash_bytes,
    )

    method = getattr(type(reader), "transactions_in_account_block", None)
    ref = tx.get("block_ref")
    if block_evidence is None or method is None or not isinstance(ref, dict):
        return await admitted(reader.exact_transaction, source_hash)
    account = _address(tx.get("account"))
    identity = _block_identity(ref, provider="toncenter")
    key = ("toncenter-account-block", network, account,
           str(identity[0]), identity[1], str(identity[2]))
    rows = block_evidence.get(key)
    if rows is None:
        try:
            page = await admitted(
                reader.transactions_in_account_block, account, ref
            )
        except Exception as exc:
            if not _batch_filter_unsupported(exc):
                raise
            page = None
        values = (
            page.get("transactions") if isinstance(page, dict) else None
        )
        # Saturation does not establish uniqueness over the whole
        # account/block. Retain the exact-hash request for that case.
        checked = {}
        if isinstance(values, list) and 0 < len(values) < 1000:
            try:
                for row in values:
                    ident = hash_bytes(row.get("hash")).hex()
                    if (
                        ident in checked
                        or _address(row.get("account")) != account
                        or _block_identity(
                            row.get("block_ref"), provider="toncenter"
                        ) != identity
                    ):
                        raise ValueError("ambiguous account block")
                    # Do not cache pending, emulated or unindexed rows.
                    toncenter_finality_observation(
                        {"transactions": [row]}, ident
                    )
                    checked[ident] = row
            except (AttributeError, TypeError, ValueError, KeyError):
                checked = {}
        # Cache an empty result as a disabled batch, not absence or
        # financial evidence. Avoid reissuing the same doomed batch.
        rows = checked
        block_evidence[key] = rows
    if rows is not None:
        row = rows.get(hash_bytes(source_hash).hex())
        if row is not None:
            return {"transactions": [row]}
    return await admitted(reader.exact_transaction, source_hash)


async def _finality_for_transaction(
    admitted, reader, provider, network, head, tx, source_hash,
    *, block_evidence=None,
) -> int:
    # Reuse positively verified immutable block evidence inside one
    # provider/network pass. Never reuse a transaction's finality for
    # another hash without running the full membership validator.
    if provider == "toncenter":
        exact = await _center_exact_in_block(
            admitted, reader, tx, source_hash, network, block_evidence,
        )
        seqno = toncenter_finality_observation(exact, source_hash)
        ref = exact["transactions"][0].get("block_ref")
        if not isinstance(ref, dict) or seqno > head:
            raise ValueError("missing or unindexed block reference")
        key: tuple[str, ...] = (
            provider, network, str(seqno), str(ref.get("workchain")),
            str(ref.get("shard")), str(ref.get("seqno")),
        )
        blocks = (
            block_evidence.get(key) if block_evidence is not None
            else None
        )
        if blocks is None:
            blocks = await admitted(
                reader.masterchain_member_block, ref, seqno
            )
        confirmed = toncenter_block_membership(
            tx, exact, blocks, network=network, head_seqno=head
        )
        if block_evidence is not None:
            block_evidence[key] = blocks
        return confirmed
    block_id = tx.get("block")
    if not isinstance(block_id, str):
        raise ValueError("missing TonAPI block")
    key = (provider, network, block_id)
    cached = (
        block_evidence.get(key) if block_evidence is not None else None
    )
    if cached is not None:
        block, members, interval, seqno = cached
        if seqno <= head and tonapi_block_membership(
            tx, block, members, interval, network=network
        ):
            return seqno
        raise ValueError("cached block membership did not qualify")
    block = await admitted(reader.block, block_id)
    lower = tonapi_masterchain_reference(block, network=network)
    members = await admitted(reader.block_transactions, block_id)
    # Bounded positive lookup; never infer inclusion from sequence
    # distance.
    for seqno in range(lower, min(head, lower + 7) + 1):
        interval = await admitted(reader.masterchain_blocks, seqno)
        if tonapi_block_membership(
            tx, block, members, interval, network=network
        ):
            if block_evidence is not None:
                block_evidence[key] = (block, members, interval, seqno)
            return seqno
    raise ValueError(
        "masterchain inclusion not demonstrated in lookup budget"
    )


def _pinned_masterchain_matches(
    ref: dict, *, seqno: int, root: str, file: str
) -> bool:
    from app.integrations.ton_sdk_evidence import hash_bytes
    from app.integrations.ton_sdk_pagination import unsigned_int

    return (
        type(ref.get("workchain")) is int
        and ref["workchain"] == -1
        and str(ref.get("shard")).lower()
        in (
            "8000000000000000",
            "-9223372036854775808",
            "9223372036854775808",
        )
        and unsigned_int(ref.get("seqno")) == seqno
        and hash_bytes(ref.get("root_hash")).hex() == root
        and hash_bytes(ref.get("file_hash")).hex() == file
    )


async def collect_account_state_candidates(
    reader,
    result: ProviderPass,
    *,
    network: str,
    wallet: str,
    masters: dict[str, str],
    budget: ProviderPassBudget,
    snapshot_seqno: int | None = None,
):
    (
        'Obtain provider-specific pinned account state, never an '
        'authenticated anchor.'
    )
    from app.integrations.ton_account_state import (
        historical_jetton_wallet_binding,
    )
    from app.integrations.ton_sdk_evidence import _address, hash_bytes
    from app.integrations.ton_sdk_pagination import _rows, unsigned_int

    provider = result.provider
    seqno = masterchain_head_seqno(
        provider, result.masterchain or {}, network=network
    )
    selected = result.masterchain
    if snapshot_seqno is not None:
        if (
            type(snapshot_seqno) is not int
            or not 0 < snapshot_seqno <= seqno
        ):
            raise ValueError(
                "invalid historical account state snapshot sequence"
            )
        if snapshot_seqno != seqno:
            budget.require_admission()
            if provider == "tonapi":
                selected = await reader.block(
                    f"(-1,8000000000000000,{snapshot_seqno})"
                )
            else:
                rows = _rows(
                    await reader.historical_masterchain_block(
                        snapshot_seqno
                    ),
                    "blocks",
                )
                if len(rows) != 1:
                    raise ValueError(
                        
                            'missing or ambiguous historical '
                            'masterchain block'
                        
                    )
                selected = {"last": rows[0]}
            seqno = masterchain_head_seqno(
                provider, selected, network=network
            )
            if seqno != snapshot_seqno:
                raise ValueError(
                    
                        'historical masterchain lookup returned a '
                        'different block'
                    
                )
    if selected is None:
        raise ValueError("missing masterchain evidence")
    head = selected if provider == "tonapi" else selected["last"]
    root, file = (
        hash_bytes(head["root_hash"]).hex(),
        hash_bytes(head["file_hash"]).hex(),
    )
    target = f"(-1,8000000000000000,{seqno},{root},{file})"
    accounts = {"native": _address(wallet)}
    if set(masters) != {"EFHC", "USDT"}:
        raise ValueError("all configured wallets required")
    accounts.update(
        {
            asset: jetton_wallet_observation(
                provider,
                result.wallets[asset],
                owner=wallet,
                master=master,
            )
            for asset, master in masters.items()
            if asset in result.wallets
            and f"wallet:{asset}" not in result.errors
        }
    )
    if len(set(accounts.values())) != len(accounts):
        raise ValueError("ambiguous account state scope")
    snapshot = (
        unsigned_int(head["gen_utime"]) if "gen_utime" in head else None
    )
    if snapshot_seqno is not None and not snapshot:
        raise ValueError(
            "historical masterchain block is missing its timestamp"
        )
    result.account_state_masterchain = (
        selected if snapshot_seqno is not None else None
    )
    for asset, account in accounts.items():
        budget.require_admission()
        if provider == "tonapi":
            state = await reader.raw_account_state(
                account, target_block=target
            )
            ref = state["id"]
            if (
                not _pinned_masterchain_matches(
                    ref, seqno=seqno, root=root, file=file
                )
                or any(
                    not isinstance(state.get(k), str) or not state[k]
                    for k in ("proof", "shard_proof")
                )
                or not isinstance(state.get("state"), str)
                or not isinstance(state.get("shardblk"), dict)
            ):
                raise ValueError(
                    "raw account state target or proof missing"
                )
            kind = "raw_proof_unverified"
        else:
            state = await reader.historical_account_state(
                account, seqno=seqno
            )
            ref, last = state["block_id"], state["last_transaction_id"]
            if not _pinned_masterchain_matches(
                ref, seqno=seqno, root=root, file=file
            ):
                raise ValueError(
                    "historical account state target conflict"
                )
            lt = unsigned_int(last.get("lt"))
            tx = hash_bytes(last.get("hash"))
            if not 0 <= lt < 2**64 or (lt == 0) != (tx == bytes(32)):
                raise ValueError("invalid historical last transaction")
            if lt:
                budget.require_admission()
                exact = await reader.exact_transaction(tx.hex())
                tx_seq = toncenter_finality_observation(exact, tx.hex())
                row = exact["transactions"][0]
                if (
                    tx_seq > seqno
                    or _address(row["account"]) != account
                    or unsigned_int(row["lt"]) != lt
                ):
                    raise ValueError(
                        "historical last transaction conflict"
                    )
                budget.require_admission()
                blocks = await reader.masterchain_member_block(
                    row["block_ref"], tx_seq
                )
                toncenter_block_membership(
                    row,
                    exact,
                    blocks,
                    network=network,
                    head_seqno=seqno,
                )
            else:
                exact, blocks = None, None
            kind = "node_reported_state_unverified"
        result.account_state_candidates[asset] = {
            "network": network,
            "provider": provider,
            "account": account,
            "masterchain_seqno": seqno,
            "root_hash": root,
            "file_hash": file,
            "kind": kind,
            "authenticated": False,
            "response": state,
        }
        candidate = result.account_state_candidates[asset]
        if asset != "native" and snapshot is not None:
            try:
                binding = historical_jetton_wallet_binding(
                    provider,
                    state,
                    account=account,
                    owner=wallet,
                    master=masters[asset],
                    network=network,
                    snapshot_utime=snapshot,
                )
            except ValueError as exc:
                candidate["historical_wallet_binding_error"] = str(exc)
            else:
                if binding is not None:
                    candidate["historical_wallet_binding"] = binding
        if provider == "toncenter":
            candidate.update(
                last_transaction=exact, membership_blocks=blocks
            )
            # The approved provider-trust model uses node-reported
            # historical
            # state, not a cryptographic Merkle proof. Timestamp belongs
            # to the
            # pinned masterchain block, not the time of the HTTP
            # response.
            if (
                lt
                and snapshot is not None
                and snapshot > 0
                and 0 < unsigned_int(row.get("now")) <= snapshot
            ):
                candidate["provider_attested_anchor"] = {
                    "network": network,
                    "provider": provider,
                    "account": account,
                    "anchor_hash": tx.hex(),
                    "anchor_lt": lt,
                    "snapshot_utime": snapshot,
                }


def _provider_attested_usdt_zero(
    result: ProviderPass,
    *,
    network: str,
    wallet: str,
    masters: dict[str, str],
    progress,
) -> dict[str, Any] | None:
    from app.integrations.ton_sdk_evidence import _address

    if (
        set(result.errors) != {"wallet:USDT"}
        or result.admission_closed
        or set(masters) != {"EFHC", "USDT"}
        or set(progress) != {"native", "jetton"}
        or set(result.scans) != set(progress)
        or any(
            state.before_lt is not None for state in progress.values()
        )
        or any(
            not scan.exhausted
            or scan.reason != "end_of_history"
            or scan.next_before_lt is not None
            for scan in result.scans.values()
        )
    ):
        return None
    evidence = result.zero_operation_windows.get("USDT")
    if not evidence:
        return None
    state = progress["jetton"]
    lower, upper = (
        evidence.get("masterchain_lower"),
        evidence.get("masterchain_upper"),
    )
    count = evidence.get("operation_count")
    account = evidence.get("account")
    if (
        evidence.get("provider") != result.provider
        or evidence.get("network") != network
        or evidence.get("owner") != _address(wallet)
        or evidence.get("master") != _address(masters["USDT"])
        or evidence.get("window_start") != state.window_start
        or evidence.get("window_end") != state.window_end
        or not isinstance(account, str)
        or _address(account) != account
        or not evidence.get("blocks")
        or type(count) is not int
        or count != 0
        or type(lower) is not int
        or type(upper) is not int
    ):
        return None
    head = masterchain_head_seqno(
        result.provider, result.masterchain or {}, network=network
    )
    return evidence if 0 < lower < upper <= head else None


def provider_attested_anchors(
    result: ProviderPass,
    *,
    network: str,
    wallet: str,
    masters: dict[str, str],
    progress,
) -> dict[str, dict]:
    (
        'Build the positive anchors for an independently attested '
        'window.\n\n    TonAPI contributes the explicit last hash/LT '
        'from the addressed pinned\n    ShardAccount. Its first chain '
        'row must still pass exact membership before\n    becoming '
        'window evidence. A proved zero USDT interval has its own '
        'evidence.\n    '
    )
    from app.integrations.ton_account_state import (
        _USDT_MASTER,
        tonapi_pinned_last_transaction,
        tonapi_pinned_usdt_last_transaction,
    )
    from app.integrations.ton_sdk_evidence import _address, hash_bytes
    from app.integrations.ton_sdk_pagination import unsigned_int

    zero_usdt = _provider_attested_usdt_zero(
        result,
        network=network,
        wallet=wallet,
        masters=masters,
        progress=progress,
    )
    assets = (
        {"native", "EFHC"} if zero_usdt else {"native", "EFHC", "USDT"}
    )
    if (
        (not result.complete_scan and not zero_usdt)
        or set(result.account_state_candidates) != assets
        or set(masters) != {"EFHC", "USDT"}
        or set(progress) != {"native", "jetton"}
        or any(p.before_lt is not None for p in progress.values())
    ):
        return {}
    selected = result.account_state_masterchain or result.masterchain
    seqno = masterchain_head_seqno(
        result.provider, selected or {}, network=network
    )
    if selected is None:
        raise ValueError("missing masterchain evidence")
    head = selected if result.provider == "tonapi" else selected["last"]
    snapshot = unsigned_int(head["gen_utime"])
    root, file = (
        hash_bytes(head["root_hash"]).hex(),
        hash_bytes(head["file_hash"]).hex(),
    )
    accounts = {"native": _address(wallet)}
    accounts.update(
        {
            asset: jetton_wallet_observation(
                result.provider,
                result.wallets[asset],
                owner=wallet,
                master=master,
            )
            for asset, master in masters.items()
            if asset in assets
        }
    )
    if len(set(accounts.values())) != len(assets) or (
        zero_usdt and zero_usdt["account"] in accounts.values()
    ):
        raise ValueError("ambiguous attested accounts")
    anchors = {}
    for asset, account in accounts.items():
        candidate = result.account_state_candidates[asset]
        cap = "native" if asset == "native" else "jetton"
        if (
            candidate.get("network") != network
            or candidate.get("provider") != result.provider
            or candidate.get("account") != account
            or candidate.get("masterchain_seqno") != seqno
            or candidate.get("root_hash") != root
            or candidate.get("file_hash") != file
            or candidate.get("authenticated") is not False
            or snapshot <= progress[cap].window_end
        ):
            return {}
        if asset != "native":
            binding = candidate.get("historical_wallet_binding")
            if (
                not isinstance(binding, dict)
                or binding.get("account") != account
                or binding.get("owner") != _address(wallet)
                or binding.get("master") != _address(masters[asset])
            ):
                return {}
        if result.provider == "tonapi":
            if candidate.get("kind") != "raw_proof_unverified":
                return {}
            response = candidate["response"]
            if not _pinned_masterchain_matches(
                response["id"], seqno=seqno, root=root, file=file
            ):
                raise ValueError(
                    "TonAPI pinned account state target conflict"
                )
            if (
                asset == "USDT"
                and network == "mainnet"
                and _address(masters[asset]) == _USDT_MASTER
            ):
                last = tonapi_pinned_usdt_last_transaction(
                    response,
                    account=account,
                    owner=wallet,
                    master=masters[asset],
                    network=network,
                    snapshot_utime=snapshot,
                )
            else:
                last = tonapi_pinned_last_transaction(
                    response,
                    account=account,
                    network=network,
                    snapshot_utime=snapshot,
                )
            if last is None:
                return {}
            tx, lt = last
            anchors[asset] = {
                "network": network,
                "provider": result.provider,
                "account": account,
                "anchor_hash": tx,
                "anchor_lt": lt,
                "snapshot_utime": snapshot,
            }
            continue
        anchor = candidate.get("provider_attested_anchor")
        if (
            not isinstance(anchor, dict)
            or candidate.get("kind") != "node_reported_state_unverified"
            or anchor.get("network") != network
            or anchor.get("provider") != result.provider
            or anchor.get("account") != account
            or anchor.get("snapshot_utime") != snapshot
        ):
            return {}
        state = candidate["response"]["last_transaction_id"]
        tx = hash_bytes(state["hash"]).hex()
        lt = unsigned_int(state["lt"])
        exact = candidate["last_transaction"]
        row = exact["transactions"][0]
        if (
            not 0 < lt < 2**64
            or anchor.get("anchor_hash") != tx
            or anchor.get("anchor_lt") != lt
            or hash_bytes(row["hash"]).hex() != tx
            or _address(row["account"]) != account
            or unsigned_int(row["lt"]) != lt
            or not 0 < unsigned_int(row["now"]) <= snapshot
        ):
            raise ValueError("attested last transaction conflict")
        toncenter_block_membership(
            row,
            exact,
            candidate["membership_blocks"],
            network=network,
            head_seqno=seqno,
        )
        anchors[asset] = dict(anchor)
    return anchors


async def collect_provider_attested_windows(
    reader,
    result: ProviderPass,
    *,
    network: str,
    wallet: str,
    masters: dict[str, str],
    progress,
    budget: ProviderPassBudget,
    max_transactions: int,
):
    (
        'Run the existing range comparison from independently acquired '
        'state.\n\n    Store separately from injected CI fixtures. The '
        'result is read-only and\n    requires historical wallet '
        'binding before comparing a provider window.\n    '
    )
    from app.integrations.ton_usdt_zero_window import (
        HistoricalZeroEvidenceError,
        tonapi_usdt_zero_window,
        toncenter_usdt_zero_window,
    )

    if (
        "wallet:USDT" in result.errors
        and "USDT" not in result.zero_operation_windows
        and not result.admission_closed
    ):
        proof = (
            tonapi_usdt_zero_window
            if result.provider == "tonapi"
            else toncenter_usdt_zero_window
        )
        try:
            head = masterchain_head_seqno(
                result.provider,
                result.masterchain or {},
                network=network,
            )
            result.zero_operation_windows["USDT"] = await proof(
                reader,
                network=network,
                owner=wallet,
                master=masters["USDT"],
                head_seqno=head,
                progress=progress["jetton"],
                scan=result.scans["jetton"],
                budget=budget,
            )
        except RequestAdmissionClosed:
            result.admission_closed = True
            return
        except HistoricalZeroEvidenceError as exc:
            result.errors["historical_zero:USDT"] = exc.code
        except Exception as exc:
            result.errors["historical_zero:USDT"] = type(exc).__name__
    anchors = provider_attested_anchors(
        result,
        network=network,
        wallet=wallet,
        masters=masters,
        progress=progress,
    )
    if not anchors:
        return
    zero_usdt = _provider_attested_usdt_zero(
        result,
        network=network,
        wallet=wallet,
        masters=masters,
        progress=progress,
    )
    await _collect_window_evidence(
        reader,
        result,
        network=network,
        wallet=wallet,
        masters=masters,
        progress=progress,
        anchors=anchors,
        budget=budget,
        max_transactions=max_transactions,
        windows=result.provider_attested_windows,
        anchor_kind="provider_attested_anchor",
        zero_usdt=zero_usdt,
    )


async def collect_isolated_window_evidence(
    reader,
    result: ProviderPass,
    *,
    network: str,
    wallet: str,
    masters: dict[str, str],
    progress,
    anchors,
    budget: ProviderPassBudget,
    max_transactions: int,
):
    (
        'Exercise the entire chain/index comparison using supplied CI '
        'anchor fixtures.\n\n    Anchor authentication is deliberately '
        'outside this qualification contract.\n    Never call this '
        'path from a live financial scheduler with unverified state.\n '
        '   Keep all three account chains and their inclusion evidence '
        'for audit.\n    '
    )
    await _collect_window_evidence(
        reader,
        result,
        network=network,
        wallet=wallet,
        masters=masters,
        progress=progress,
        anchors=anchors,
        budget=budget,
        max_transactions=max_transactions,
        windows=result.isolated_windows,
        anchor_kind="anchor_fixture",
    )


async def _collect_window_evidence(
    reader,
    result: ProviderPass,
    *,
    network: str,
    wallet: str,
    masters: dict[str, str],
    progress,
    anchors,
    budget: ProviderPassBudget,
    max_transactions: int,
    windows,
    anchor_kind: str,
    zero_usdt: dict[str, Any] | None = None,
):
    from app.integrations.ton_account_state import _USDT_MASTER
    from app.integrations.ton_jetton_body import (
        _USDT_WALLET_LIBRARY_COMMITMENT,
    )
    from app.integrations.ton_sdk_evidence import _address
    from app.lib.ton_address import canonicalize_ton_address

    if (not result.complete_scan and not zero_usdt) or any(
        p.before_lt is not None for p in progress.values()
    ):
        return
    assets = (
        {"native", "EFHC"} if zero_usdt else {"native", "EFHC", "USDT"}
    )
    if set(masters) != {"EFHC", "USDT"} or set(anchors) != assets:
        raise ValueError("incomplete historical account evidence")
    provider = result.provider
    live_head = masterchain_head_seqno(
        provider, result.masterchain or {}, network=network
    )
    selected = (
        result.account_state_masterchain
        if anchor_kind == "provider_attested_anchor"
        else None
    )
    head = (
        masterchain_head_seqno(provider, selected, network=network)
        if selected
        else live_head
    )
    accounts = {"native": canonicalize_ton_address(wallet)}
    accounts.update(
        {
            asset: jetton_wallet_observation(
                provider,
                result.wallets[asset],
                owner=wallet,
                master=master,
            )
            for asset, master in masters.items()
            if asset in assets
        }
    )
    if len(set(accounts.values())) != len(assets):
        raise ValueError("ambiguous account anchors")
    for asset, account in accounts.items():
        cap = "native" if asset == "native" else "jetton"
        state = progress[cap]
        anchor = anchors[asset]
        if (
            set(anchor)
            != {
                "network",
                "provider",
                "account",
                "anchor_hash",
                "anchor_lt",
                "snapshot_utime",
            }
            or anchor["network"] != network
            or anchor["provider"] != provider
            or canonicalize_ton_address(anchor["account"]) != account
        ):
            raise ValueError("anchor scope mismatch")
        args = dict(
            provider=provider,
            account=account,
            anchor_hash=anchor["anchor_hash"],
            anchor_lt=anchor["anchor_lt"],
            snapshot_utime=anchor["snapshot_utime"],
            window_start=state.window_start,
            window_end=state.window_end,
            head_seqno=head,
        )
        usdt_library = (
            provider == "tonapi"
            and anchor_kind == "provider_attested_anchor"
            and asset == "USDT"
            and network == "mainnet"
            and _address(masters[asset]) == _USDT_MASTER
        )
        if usdt_library:
            binding = result.account_state_candidates[asset].get(
                "historical_wallet_binding"
            )
            if (
                not isinstance(binding, dict)
                or binding.get("account") != account
                or binding.get("owner") != _address(wallet)
                or binding.get("master") != _USDT_MASTER
                or binding.get("code_hash") != _USDT_WALLET_LIBRARY_COMMITMENT
            ):
                raise ValueError("missing pinned USDT transaction binding")
        library_scope: dict[str, Any] = (
            {"usdt_library": True} if usdt_library else {}
        )
        rows, membership = await fetch_account_chain_window(
            reader,
            network=network,
            budget=budget,
            max_transactions=max_transactions,
            **library_scope,
            **args,
        )
        comparison = dict(
            **args,
            chain_rows=rows,
            membership=membership,
            scan=result.scans[cap],
            resumed=False,
        )
        if cap == "native":
            matched = compare_native_account_window(**comparison)
            unresolved: tuple[str, ...] = ()
        else:
            compared = compare_jetton_account_window(
                **comparison,
                **library_scope,
                owner=wallet,
                master=masters[asset],
                observations=[
                    i
                    for i in result.observations
                    if i.get("capability") == cap
                ],
            )
            matched = (
                compared["matched_receivers"]
                + compared["matched_senders"]
            )
            unresolved = compared["unresolved_chain"]
        windows[asset] = {
            **args,
            anchor_kind: dict(anchor),
            "capability": cap,
            "chain_rows": rows,
            "membership": membership,
            "matched": matched,
            "unresolved": unresolved,
        }
    if zero_usdt is not None:
        windows["USDT"] = {
            "provider": provider,
            "account": zero_usdt["account"],
            "capability": "jetton",
            "window_start": zero_usdt["window_start"],
            "window_end": zero_usdt["window_end"],
            "head_seqno": live_head,
            "zero_operation_evidence": dict(zero_usdt),
            "chain_rows": (),
            "membership": {},
            "matched": (),
            "unresolved": (),
        }


async def fetch_account_chain_window(
    reader: Any,
    *,
    provider: Provider,
    network: str,
    account: str,
    anchor_hash: str,
    anchor_lt: int,
    snapshot_utime: int,
    window_start: int,
    window_end: int,
    head_seqno: int,
    budget: ProviderPassBudget,
    max_transactions: int,
    usdt_library: bool = False,
) -> tuple[tuple[dict[str, Any], ...], dict[str, int]]:
    (
        'Read exact predecessors with provider membership evidence.\n\n'
        '    An independently verified finalized account-state anchor '
        'is still a\n    prerequisite. This routine does not '
        "authenticate that anchor, reconcile\n    the indexer's "
        'transfer history, account for rows or advance a watermark.\n  '
        '  On cutoff, malformed evidence or an uncovered tail it '
        'raises, never\n    returning a complete chain. It is a '
        'qualification-only building block.\n    '
    )
    from app.integrations.ton_sdk_evidence import (
        _address,
        account_chain_window,
        account_predecessor,
        hash_bytes,
    )
    from app.integrations.ton_sdk_pagination import unsigned_int

    if (
        provider not in ("tonapi", "toncenter")
        or (usdt_library and provider != "tonapi")
        or type(max_transactions) is not int
        or not 1 <= max_transactions <= 10000
        or type(anchor_lt) is not int
        or not 0 < anchor_lt < 2**64
        or type(head_seqno) is not int
        or head_seqno <= 0
        or any(
            type(v) is not int
            for v in (window_start, window_end, snapshot_utime)
        )
        or not 0 <= window_start < window_end < snapshot_utime
    ):
        raise ValueError("invalid account chain request")
    expected_hash, expected_lt = hash_bytes(anchor_hash), anchor_lt
    expected_account = _address(account)
    previous_time = snapshot_utime
    rows: list[dict[str, Any]] = []
    membership: dict[str, int] = {}
    block_evidence: dict[tuple[str, ...], Any] = {}

    async def admitted(call, *args, **kwargs):
        budget.require_admission()
        return await call(*args, **kwargs)

    for _ in range(max_transactions):
        key = expected_hash.hex()
        exact = await admitted(reader.exact_transaction, key)
        if provider == "toncenter":
            values = (
                exact.get("transactions")
                if isinstance(exact, dict)
                else None
            )
            if not isinstance(values, list) or len(values) != 1:
                raise ValueError(
                    "missing or ambiguous account transaction"
                )
            row = values[0]
        else:
            row = exact
        if not isinstance(row, dict):
            raise ValueError("invalid account transaction")
        timestamp = unsigned_int(
            row.get("utime" if provider == "tonapi" else "now")
        )
        if (
            hash_bytes(row.get("hash")) != expected_hash
            or unsigned_int(row.get("lt")) != expected_lt
            or _address(row.get("account")) != expected_account
            or not 0 < timestamp <= previous_time
            or key in membership
        ):
            raise ValueError("account predecessor evidence conflict")
        membership[key] = await _finality_for_transaction(
            admitted,
            reader,
            provider,
            network,
            head_seqno,
            row,
            key,
            block_evidence=block_evidence,
        )
        rows.append(row)
        if timestamp < window_start:
            break
        prev_hash, prev_lt = (
            account_predecessor(provider, row, usdt_library=True)
            if usdt_library else account_predecessor(provider, row)
        )
        if prev_lt == 0:
            # The structural check below validates explicit genesis.
            break
        if prev_hash == bytes(32) or not 0 < prev_lt < expected_lt:
            raise ValueError("invalid account predecessor")
        expected_hash, expected_lt, previous_time = (
            prev_hash,
            prev_lt,
            timestamp,
        )

    account_chain_window(
        provider,
        rows,
        account=account,
        anchor_hash=anchor_hash,
        anchor_lt=anchor_lt,
        snapshot_utime=snapshot_utime,
        window_start=window_start,
        window_end=window_end,
        **({"usdt_library": True} if usdt_library else {}),
    )
    return tuple(rows), membership


def compare_native_account_window(
    *,
    provider: Provider,
    account: str,
    anchor_hash: str,
    anchor_lt: int,
    snapshot_utime: int,
    window_start: int,
    window_end: int,
    head_seqno: int,
    chain_rows: tuple[dict[str, Any], ...],
    membership: dict[str, int],
    scan: ProviderScan,
    resumed: bool,
) -> tuple[str, ...]:
    (
        'Compare a full native index scan to an independently anchored '
        'chain.\n\n    Returns matching transaction identities for '
        'qualification only, not a\n    financial disposition or a '
        'coverage watermark. The caller must prove\n    the anchor, '
        'finalized inclusion and provenance of membership separately.\n'
        '    No inbound-only filter: outgoing, failed and nonfinancial '
        'rows matter.\n    '
    )
    from app.integrations.ton_sdk_evidence import (
        _address,
        account_chain_window,
        account_predecessor,
        hash_bytes,
    )
    from app.integrations.ton_sdk_pagination import unsigned_int

    if (
        resumed is not False
        or scan.exhausted is not True
        or scan.reason != "end_of_history"
        or scan.next_before_lt is not None
        or type(head_seqno) is not int
        or head_seqno <= 0
    ):
        raise ValueError("native scan is not an entire window")
    identities = account_chain_window(
        provider,
        list(chain_rows),
        account=account,
        anchor_hash=anchor_hash,
        anchor_lt=anchor_lt,
        snapshot_utime=snapshot_utime,
        window_start=window_start,
        window_end=window_end,
    )
    expected_members = {
        hash_bytes(row.get("hash")).hex() for row in chain_rows
    }
    if (
        not isinstance(membership, dict)
        or set(membership) != expected_members
        or any(
            type(v) is not int or not 0 < v <= head_seqno
            for v in membership.values()
        )
    ):
        raise ValueError("incomplete account membership")
    wanted = {key.hex() for key in identities}
    time_key = "utime" if provider == "tonapi" else "now"
    expected = {
        hash_bytes(row["hash"]).hex(): row
        for row in chain_rows
        if hash_bytes(row["hash"]).hex() in wanted
    }
    observed: set[str] = set()
    for row in scan.records:
        key = hash_bytes(row.get("hash")).hex()
        if (
            key in observed
            or key not in expected
            or _address(row.get("account")) != _address(account)
        ):
            raise ValueError(
                "native index extra, duplicate or wrong account"
            )
        other = expected[key]
        if (
            unsigned_int(row.get("lt")) != unsigned_int(other.get("lt"))
            or unsigned_int(row.get(time_key))
            != unsigned_int(other.get(time_key))
            or account_predecessor(provider, row)
            != account_predecessor(provider, other)
        ):
            raise ValueError("native index transaction conflict")
        observed.add(key)
    if observed != wanted:
        raise ValueError("native index omitted account transaction")
    return tuple(key.hex() for key in identities)


def compare_jetton_account_window(
    *,
    provider: Provider,
    owner: str,
    master: str,
    account: str,
    anchor_hash: str,
    anchor_lt: int,
    snapshot_utime: int,
    window_start: int,
    window_end: int,
    head_seqno: int,
    chain_rows: tuple[dict[str, Any], ...],
    membership: dict[str, int],
    scan: ProviderScan,
    observations: list[dict[str, Any]],
    resumed: bool,
    usdt_library: bool = False,
) -> dict[str, tuple[str, ...]]:
    (
        'Compare one configured recipient Jetton-wallet chain to owner '
        'history.\n\n    Caller independently establishes anchor, '
        'historical wallet ownership,\n    inclusion provenance and '
        'trace/path evidence. Other owner-history assets\n    are '
        "outside this wallet's scope, not globally accounted. Every "
        'chain\n    transaction stays visible; unmatched '
        'non-transfer/unknown rows remain\n    unresolved. No '
        'settlement identity selection or financial watermark.\n    '
    )
    from app.integrations.ton_account_state import _USDT_MASTER
    from app.integrations.ton_sdk_evidence import (
        _address,
        _message_body_agreement,
        _opcode,
        _successful_jetton_tx,
        account_chain_window,
        hash_bytes,
    )
    from app.integrations.ton_sdk_pagination import unsigned_int

    if (
        resumed is not False
        or scan.exhausted is not True
        or scan.reason != "end_of_history"
        or scan.next_before_lt is not None
        or type(head_seqno) is not int
        or head_seqno <= 0
        or len(observations) != len(scan.records)
    ):
        raise ValueError("Jetton scan is not an entire window")
    account, owner, master = map(_address, (account, owner, master))
    if usdt_library and (provider != "tonapi" or master != _USDT_MASTER):
        raise ValueError("invalid pinned USDT transaction scope")
    identities = account_chain_window(
        provider,
        list(chain_rows),
        account=account,
        anchor_hash=anchor_hash,
        anchor_lt=anchor_lt,
        snapshot_utime=snapshot_utime,
        window_start=window_start,
        window_end=window_end,
        usdt_library=usdt_library,
    )
    members = {hash_bytes(row.get("hash")).hex() for row in chain_rows}
    if (
        not isinstance(membership, dict)
        or set(membership) != members
        or any(
            type(v) is not int or not 0 < v <= head_seqno
            for v in membership.values()
        )
    ):
        raise ValueError("incomplete Jetton account membership")
    keys = tuple(h.hex() for h in identities)
    chain = {hash_bytes(row["hash"]).hex(): row for row in chain_rows}
    candidates = set()
    for key in keys:
        incoming = chain[key].get("in_msg")
        if isinstance(incoming, dict):
            try:
                opcode = _opcode(provider, incoming)
            except ValueError:
                # Unknown remains unresolved; never deemed nonfinancial.
                continue
            if opcode == 0x178D4519:
                candidates.add(key)
    matched: set[str] = set()
    matched_senders: set[str] = set()
    time_key = "utime" if provider == "tonapi" else "now"
    for raw, item in zip(scan.records, observations, strict=False):
        if item.get("capability") != "jetton" or item.get("raw") != raw:
            raise ValueError("Jetton history/observation conflict")
        obs = jetton_observation(provider, raw)
        if not window_start <= obs.utime <= window_end:
            raise ValueError("Jetton history outside window")
        if obs.master != master:
            continue
        if obs.source == owner and obs.destination != owner:
            path, proof = (
                item.get("jetton_path"),
                item.get("path_finality"),
            )
            if (
                item.get("transfer_direction") != "outgoing"
                or item.get("block_membership") is not True
                or not isinstance(path, dict)
                or not isinstance(proof, dict)
                or _address(path.get("sender_wallet")) != account
                or hash_bytes(path.get("source_transaction"))
                != obs.hash_binary
            ):
                raise ValueError("missing outgoing path evidence")
            key, receiver = (
                hash_bytes(path[k]).hex()
                for k in ("sender_tx", "receiver_tx")
            )
            notice = path.get("notification_tx")
            hashes = {key, receiver} | (
                {hash_bytes(notice).hex()}
                if notice is not None
                else set()
            )
            if (
                len(hashes) != (3 if notice is not None else 2)
                or set(proof) != hashes
                or any(
                    type(v) is not int or not 0 < v <= head_seqno
                    for v in proof.values()
                )
                or key not in keys
                or key in candidates
                or key in matched_senders
                or key == receiver
                or obs.hash_binary.hex() not in (key, receiver)
                or proof.get(key) != membership[key]
                or type(proof.get(receiver)) is not int
                or not 0 < proof[receiver] <= head_seqno
            ):
                raise ValueError("outgoing chain identity conflict")
            sender_row = chain[key]
            _successful_jetton_tx(provider, sender_row)
            if unsigned_int(sender_row[time_key]) > obs.utime or (
                obs.hash_binary.hex() == key
                and unsigned_int(sender_row[time_key]) != obs.utime
            ):
                raise ValueError("outgoing chain time conflict")
            message = hash_bytes(path["internal_message"])
            messages = sender_row.get("out_msgs")
            if not isinstance(messages, list):
                raise ValueError("missing sender chain outputs")
            outgoing = [
                m
                for m in messages
                if hash_bytes(m.get("hash")) == message
            ]
            if (
                len(outgoing) != 1
                or outgoing[0].get("bounced") is not False
                or _address(outgoing[0].get("source")) != account
                or _address(outgoing[0].get("destination"))
                != _address(path["recipient_wallet"])
                or _opcode(provider, outgoing[0]) != 0x178D4519
                or not _message_body_agreement(
                    provider, outgoing[0], path["internal_transfer"]
                )
                or jetton_payload_evidence(provider, raw, path)
                != item.get("jetton_payload")
            ):
                raise ValueError("outgoing chain/message conflict")
            matched_senders.add(key)
            continue
        if obs.destination != owner:
            continue
        path = item.get("jetton_path")
        proof = item.get("path_finality")
        if (
            item.get("block_membership") is not True
            or not isinstance(path, dict)
            or not isinstance(proof, dict)
            or _address(path.get("recipient_wallet")) != account
            or hash_bytes(path.get("source_transaction"))
            != obs.hash_binary
        ):
            raise ValueError("missing Jetton path evidence")
        key = hash_bytes(path.get("receiver_tx")).hex()
        sender = hash_bytes(path.get("sender_tx")).hex()
        hashes = {key, sender}
        notice = path.get("notification_tx")
        if notice is not None:
            hashes.add(hash_bytes(notice).hex())
        if (
            key in matched
            or key not in candidates
            or obs.hash_binary.hex() not in hashes
            or len(hashes) != (3 if notice is not None else 2)
            or set(proof) != hashes
            or any(
                type(v) is not int or not 0 < v <= head_seqno
                for v in proof.values()
            )
            or proof[key] != membership[key]
        ):
            raise ValueError(
                "Jetton receiver identity or membership conflict"
            )
        receiver_row = chain[key]
        incoming = receiver_row["in_msg"]
        linked = path.get("internal_transfer")
        _successful_jetton_tx(provider, receiver_row)
        if (
            not isinstance(linked, dict)
            or incoming.get("bounced") is not False
            or _address(incoming.get("destination")) != account
            or _address(incoming.get("source"))
            != _address(path.get("sender_wallet"))
            or hash_bytes(incoming.get("hash"))
            != hash_bytes(path.get("internal_message"))
            or hash_bytes(linked.get("hash"))
            != hash_bytes(incoming.get("hash"))
            or not _message_body_agreement(provider, incoming, linked)
            or unsigned_int(receiver_row.get(time_key))
            != item.get("receiver_utime", obs.utime)
        ):
            raise ValueError("Jetton receiver chain/history conflict")
        payload = jetton_payload_evidence(provider, raw, path)
        if payload != item.get("jetton_payload"):
            raise ValueError("Jetton payload conflict")
        matched.add(key)
    if matched != candidates:
        raise ValueError(
            "Jetton index omitted internal transfer candidate"
        )
    return {
        "matched_receivers": tuple(k for k in keys if k in matched),
        "matched_senders": tuple(
            k for k in keys if k in matched_senders
        ),
        "unresolved_chain": tuple(
            k for k in keys if k not in matched | matched_senders
        ),
    }
