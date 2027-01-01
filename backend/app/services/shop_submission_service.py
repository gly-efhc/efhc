"""On-demand, owner-bound Shop verification through the sole Watcher.

A submitted hint is never payment proof. It neither reserves nor
promotes provider coverage, nor suppresses the scheduled tail pass.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal, cast

from app.core.config_core import get_settings
from app.core.database_core import db_session
from app.core.logging_core import get_logger
from app.crud import payment_intents_crud
from app.crud import scheduler_maintenance_crud as maintenance
from app.domain.ton_provider_schedule import (
    PERIOD_SEC,
    PHASE_SEC,
    Provider,
    ProviderPassBudget,
    ProviderProgress,
    ProviderScope,
)
from app.identity.types import global_id_to_database, parse_global_id
from app.integrations.ton_sdk_evidence import (
    NativeObservation,
    TransferObservation,
)
from app.integrations.ton_sdk_incoming import (
    open_provider_reader,
)
from app.integrations.ton_sdk_provider_pass import (
    resolve_settlement_references,
    run_provider_pass,
)
from app.lib.ton_address import canonicalize_ton_address
from app.services.payment_intents_service import (
    _external_truth_from_row,
)
from app.services.ton_inbox_service import LOCK_KEY1, LOCK_KEY2
from app.services.watcher_service import (
    settle_sdk_verified_observations,
    watcher_retry_error,
)

logger = get_logger(__name__)

_SUBMISSION_TIMEOUT_SEC = 30


class ShopSubmissionNotFound(ValueError):
    """No matching owner-bound Shop intent."""


@dataclass(frozen=True, slots=True)
class SubmissionTarget:
    memo: str
    sender: str
    receiver: str
    asset: Literal["TON", "USDT"]
    atomic: int
    issued_at: datetime

    def matches(
        self,
        obs: NativeObservation | TransferObservation,
        master: str | None,
    ) -> bool:
        if (
            obs.source != self.sender
            or obs.destination != self.receiver
            or obs.atomic != self.atomic
        ):
            return False
        if self.asset == "TON":
            return isinstance(obs, NativeObservation)
        return (
            isinstance(obs, TransferObservation)
            and master is not None
            and obs.master == master
        )


def _intent_guard(owner: int, intent_id: int) -> tuple[int, int]:
    digest = sha256(
        f"efhc.shop.submitted:{owner}:{intent_id}".encode()
    ).digest()
    return (
        int.from_bytes(digest[:4], "big", signed=True),
        int.from_bytes(digest[4:8], "big", signed=True),
    )


async def _record_submission(
    owner: int, intent_id: int
) -> tuple[Literal["pending", "terminal"], SubmissionTarget | None]:
    # This guard is distinct from provider/ledger locks. Record the
    # hint even if every provider happens to be busy.
    params = {"owner": owner, "iid": str(intent_id)}
    async with db_session() as db:
        guard = await maintenance.try_ton_advisory_lock(
            db, *_intent_guard(owner, intent_id)
        )
        if not guard.scalar_one():
            return "pending", None
        row = (
            await payment_intents_crud.read_pending_shop_submission(
                db, {"global_id": owner, "iid": intent_id}
            )
        ).mappings().first()
        if row is None:
            known = (
                await payment_intents_crud.read_intent_status(
                    db, {"global_id": owner, "iid": intent_id}
                )
            ).mappings().first()
            if known is None or known["purpose"] != "shop_external":
                raise ShopSubmissionNotFound
            return "terminal", None
        await maintenance.mark_shop_submission(db, params)
        await db.commit()
        # No client-supplied payer, amount, hash, or memo is accepted.
        try:
            extra = row["extra"]
            external = _external_truth_from_row(row)
            asset = external.asset.value
            if asset not in ("TON", "USDT"):
                return "pending", None
            receiver = canonicalize_ton_address(row["to_address"])
            cfg = get_settings()
            if receiver != canonicalize_ton_address(
                cfg.TON_MAIN_WALLET
            ):
                return "pending", None
            target = SubmissionTarget(
                memo=str(row["payload"]),
                sender=canonicalize_ton_address(
                    extra["payer_wallet_address"]
                ),
                receiver=receiver,
                asset=cast(Literal["TON", "USDT"], asset),
                atomic=external.atomic,
                issued_at=row["created_at"],
            )
        except (KeyError, TypeError, ValueError):
            return "pending", None
        return "pending", target


async def _targeted_provider_check(
    target: SubmissionTarget, provider: Provider
) -> None:
    """Only select this intent's evidence; never claim a full scan."""
    start = int(target.issued_at.timestamp())
    # Provider windows require distinct endpoints; include a payment
    # confirmed in the same integer second as intent issuance.
    end = max(start + 1, int(datetime.now(UTC).timestamp()))
    masters = (
        {"USDT": canonicalize_ton_address(
            get_settings().USDT_JETTON_MASTER_ADDRESS
        )}
        if target.asset == "USDT"
        else {}
    )
    capability: Literal["native", "jetton"] = (
        "native" if target.asset == "TON" else "jetton"
    )
    budget = ProviderPassBudget.start()
    settings = get_settings()
    async with open_provider_reader(provider, budget=budget) as reader:
        result = await run_provider_pass(
            reader,
            provider=provider,
            network=settings.TON_NETWORK,
            wallet=target.receiver,
            masters=masters,
            progress={capability: ProviderProgress(start, end)},
            limit=100,
            max_pages=2,
            budget=budget,
            capabilities=(capability,),
            incoming_filter=lambda obs: target.matches(
                obs, masters.get("USDT")
            ),
        )
        matched = [
            item for item in result.observations
            if item.get("memo") == target.memo
            and item.get("block_membership") is True
            and isinstance(
                item.get("observation"),
                (NativeObservation, TransferObservation),
            )
            and target.matches(
                item["observation"], masters.get("USDT")
            )
        ]
        references = await resolve_settlement_references(
            reader,
            result,
            wallet=target.receiver,
            masters=masters,
            budget=budget,
            observations=matched,
        )
    if matched:
        outcomes = await settle_sdk_verified_observations(
            result,
            references=references,
            session_factory=db_session,
            require_resolved=True,
            observations=matched,
        )
        if outcomes.get("unresolved") or watcher_retry_error(outcomes):
            raise RuntimeError("SHOP_CHECK_EVIDENCE_PENDING")
    elif result.errors or result.admission_closed:
        raise RuntimeError("SHOP_CHECK_UPSTREAM_UNAVAILABLE")


async def check_shop_submission(
    *, global_id: str, intent_id: int
) -> Literal["pending", "terminal"]:
    owner = global_id_to_database(parse_global_id(global_id))
    state, target = await _record_submission(owner, intent_id)
    if state == "terminal":
        return "terminal"
    if target is None:
        return "pending"

    # Prefer the provider whose scheduled phase is not currently due.
    # Reuse its existing advisory guard and the shared legacy guard.
    # Never advance coverage or claim a scheduled dispatch slot.
    now = int(datetime.now(UTC).timestamp())
    provider: Provider = (
        "toncenter"
        if now % PERIOD_SEC < PHASE_SEC["toncenter"]
        else "tonapi"
    )
    scope = ProviderScope(
        get_settings().TON_NETWORK, provider, target.receiver, "native"
    )
    async with db_session() as lock_db:
        for keys in ((LOCK_KEY1, LOCK_KEY2), scope.advisory_keys):
            guard = await maintenance.try_ton_advisory_lock(
                lock_db, *keys
            )
            if not guard.scalar_one():
                return "pending"
        async with db_session() as db:
            admitted = await maintenance.admit_shop_submission_check(
                db, {"owner": owner, "iid": str(intent_id)}
            )
            attempt_id = admitted.scalar_one_or_none()
            if attempt_id is None:
                return "pending"
            await db.commit()
        started = time.perf_counter()
        error = None
        try:
            async with asyncio.timeout(_SUBMISSION_TIMEOUT_SEC):
                await _targeted_provider_check(target, provider)
        except TimeoutError:
            error = "SHOP_CHECK_TIMEOUT"
        except asyncio.CancelledError:
            raise
        except Exception:
            error = "SHOP_CHECK_UPSTREAM_UNAVAILABLE"
            logger.warning("Shop payment check unavailable")
        async with db_session() as db:
            await maintenance.finish_shop_submission_check(
                db,
                {
                    "id": attempt_id,
                    "status": "error" if error else "ok",
                    "error_text": error,
                    "duration": int(time.perf_counter() - started),
                },
            )
            await db.commit()

    async with db_session() as db:
        row = (
            await payment_intents_crud.read_intent_status(
                db, {"global_id": owner, "iid": intent_id}
            )
        ).mappings().first()
        if row is not None and row["status"] != "PENDING":
            return "terminal"
    return "pending"
