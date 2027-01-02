"""Owner-scoped direct EFHC lookup using the canonical Watcher writer."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.domain.ton_provider_schedule import (
    Provider,
    ProviderPassBudget,
    ProviderProgress,
)
from app.identity.types import global_id_from_database
from app.integrations.ton_memo import build_deposit_global_memo
from app.integrations.ton_sdk_evidence import TransferObservation
from app.integrations.ton_sdk_incoming import open_provider_reader
from app.integrations.ton_sdk_provider_pass import (
    resolve_settlement_references,
    run_provider_pass,
)
from app.lib.ton_address import canonicalize_ton_address
from app.services.financial_execution_window import (
    FINANCIAL_EXECUTION_WINDOW,
)
from app.services.watcher_service import (
    settle_sdk_verified_observations,
    watcher_retry_error,
)

_LOOKBACK = timedelta(minutes=45)
DirectVerificationResult = Literal["settled", "checked_no_new", "incomplete"]


async def verify_queued_direct_submission(
    global_id: int, provider: Provider, *, submitted_at: datetime
) -> DirectVerificationResult:
    """Discover only this verified owner's canonical direct deposits.

    The queue gives an owner and server-recorded submission time, never
    an amount, claimed transaction hash, or payment proof. A single
    verified transfer does not identify all submissions for this owner.
    The canonical Watcher independently settles each eligible transfer.
    """
    memo = build_deposit_global_memo(
        str(global_id_from_database(global_id))
    )
    now = datetime.now(UTC)
    if submitted_at.tzinfo is None or submitted_at > now:
        return "incomplete"
    start = int(max(
        now - FINANCIAL_EXECUTION_WINDOW, submitted_at - _LOOKBACK
    ).timestamp())
    # Keep a durable bounded submission interval even when a job is
    # retried later; regular Watcher coverage handles other transfers.
    end = int(min(now, submitted_at + _LOOKBACK).timestamp())
    if end < start:
        return "incomplete"
    end = max(start + 1, end)

    settings = get_settings()
    wallet = canonicalize_ton_address(settings.TON_MAIN_WALLET)
    master = canonicalize_ton_address(
        settings.EFHC_JETTON_MASTER_ADDRESS
    )
    masters = {"EFHC": master}

    def incoming(obs: object) -> bool:
        return (
            isinstance(obs, TransferObservation)
            and obs.destination == wallet
            and obs.master == master
            and obs.atomic > 0
            and start <= obs.utime <= end
        )

    budget = ProviderPassBudget.start()
    async with open_provider_reader(
        provider, budget=budget, interactive=True
    ) as reader:
        result = await run_provider_pass(
            reader,
            provider=provider,
            network=settings.TON_NETWORK,
            wallet=wallet,
            masters=masters,
            progress={"jetton": ProviderProgress(start, end)},
            limit=100,
            max_pages=2,
            budget=budget,
            capabilities=("jetton",),
            incoming_filter=incoming,
        )
        candidates = [
            item for item in result.observations
            if incoming(item.get("observation"))
        ]
        matched = [
            item for item in candidates
            if item.get("block_membership") is True
            and item.get("memo") == memo
        ]
        uncertain = any(
            item.get("block_membership") is not True
            and ("memo" not in item or item.get("memo") == memo)
            for item in candidates
        ) or any(
            item.get("observation") is None
            and item.get("reason") not in {
                None, "self_transfer_requires_separate_disposition"
            }
            for item in result.observations
        )
        references = await resolve_settlement_references(
            reader, result, wallet=wallet, masters=masters,
            budget=budget, observations=matched,
        )

    outcomes: dict[str, int] = {}
    if matched:
        outcomes = await settle_sdk_verified_observations(
            result,
            references=references,
            session_factory=db_session,
            require_resolved=True,
            observations=matched,
        )
    if (
        uncertain
        or result.errors
        or result.admission_closed
        or set(result.scans) != {"jetton"}
        or any(not scan.exhausted for scan in result.scans.values())
        or outcomes.get("unresolved")
        or watcher_retry_error(outcomes)
        or sum(outcomes.values()) != len(matched)
        or any(key not in {"credited", "already_final"} for key in outcomes)
    ):
        return "incomplete"

    # Never infer "paid" from a previously-final or unrelated event.
    if outcomes.get("credited"):
        return "settled"
    return "checked_no_new"
