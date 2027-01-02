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
    PHASE_RESERVE_SEC,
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
from app.services.financial_execution_window import (
    FINANCIAL_EXECUTION_WINDOW,
)
from app.services.payment_intents_service import (
    _external_truth_from_row,
)
from app.services.watcher_service import (
    settle_sdk_verified_observations,
    watcher_retry_error,
)

logger = get_logger(__name__)

_SUBMISSION_TIMEOUT_SEC = 30
_RECOVERY_TARGET_LIMIT = 32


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
    payment_deadline: datetime | None = None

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
        target = _submission_target(row)
        if target is not None:
            from app.crud.ton_verification_jobs_crud import enqueue

            await enqueue(db, kind='shop_submission', reference=str(intent_id))
        await db.commit()
        return "pending", target


def _submission_target(row) -> SubmissionTarget | None:
    # Both paths read server-owned immutable snapshots. Never accept a
    # client-supplied payer, amount, hash, or memo.
    try:
        extra = row["extra"]
        external = _external_truth_from_row(row)
        asset = external.asset.value
        if asset not in ("TON", "USDT"):
            return None
        receiver = canonicalize_ton_address(row["to_address"])
        cfg = get_settings()
        if receiver != canonicalize_ton_address(cfg.TON_MAIN_WALLET):
            return None
        return SubmissionTarget(
            memo=str(row["payload"]),
            sender=canonicalize_ton_address(
                extra["payer_wallet_address"]
            ),
            receiver=receiver,
            asset=cast(Literal["TON", "USDT"], asset),
            atomic=external.atomic,
            issued_at=row["created_at"],
            payment_deadline=row.get("expires_at"),
        )
    except (KeyError, TypeError, ValueError):
        return None


async def _targeted_provider_batch(
    targets: tuple[SubmissionTarget, ...], provider: Provider,
    *, interactive: bool = False,
) -> tuple[dict[str, int], int, bool]:
    """Read one bounded exact incoming evidence batch; no coverage."""
    now = datetime.now(UTC)
    start = max(
        int((now - FINANCIAL_EXECUTION_WINDOW).timestamp()),
        min(int(target.issued_at.timestamp()) for target in targets),
    )
    end = min(
        int(now.timestamp()),
        max(
            int((target.payment_deadline or now).timestamp())
            for target in targets
        ),
    )
    if end < start:
        return {}, 0, False
    # TON timestamps have whole-second precision: a same-second
    # submission must still open the first bounded scan interval.
    end = max(start + 1, end)
    wallet = targets[0].receiver
    if any(target.receiver != wallet for target in targets):
        raise ValueError("inconsistent Shop recovery receiver")
    masters = (
        {"USDT": canonicalize_ton_address(
            get_settings().USDT_JETTON_MASTER_ADDRESS
        )}
        if any(target.asset == "USDT" for target in targets)
        else {}
    )
    caps: list[Literal["native", "jetton"]] = []
    if any(target.asset == "TON" for target in targets):
        caps.append("native")
    if masters:
        caps.append("jetton")
    capabilities = tuple(caps)

    def incoming(obs):
        return any(
            target.matches(obs, masters.get("USDT"))
            for target in targets
        )

    budget = ProviderPassBudget.start()
    settings = get_settings()
    async with open_provider_reader(
        provider, budget=budget, interactive=interactive,
    ) as reader:
        result = await run_provider_pass(
            reader,
            provider=provider,
            network=settings.TON_NETWORK,
            wallet=wallet,
            masters=masters,
            progress={
                cap: ProviderProgress(start, end)
                for cap in capabilities
            },
            limit=100,
            max_pages=2,
            budget=budget,
            capabilities=capabilities,
            incoming_filter=incoming,
        )
        matched = [
            item for item in result.observations
            if item.get("block_membership") is True
            and isinstance(
                item.get("observation"),
                (NativeObservation, TransferObservation),
            )
            and sum(
                target.memo == item.get("memo")
                and target.matches(
                    item["observation"], masters.get("USDT")
                )
                for target in targets
            ) == 1
        ]
        references = await resolve_settlement_references(
            reader,
            result,
            wallet=wallet,
            masters=masters,
            budget=budget,
            observations=matched,
        )
    counts: dict[str, int] = {}
    if matched:
        counts = await settle_sdk_verified_observations(
            result,
            references=references,
            session_factory=db_session,
            require_resolved=True,
            observations=matched,
        )
    incomplete = (
        bool(result.errors)
        or result.admission_closed
        or set(result.scans) != set(capabilities)
        or any(not scan.exhausted for scan in result.scans.values())
    )
    return counts, len(matched), incomplete


async def _targeted_provider_check(
    target: SubmissionTarget, provider: Provider, *, interactive: bool = True,
) -> None:
    """Retain the single-intent on-demand completion contract."""
    outcomes, matched, incomplete = await _targeted_provider_batch(
        (target,), provider, interactive=interactive,
    )
    if matched:
        if outcomes.get("unresolved") or watcher_retry_error(outcomes):
            raise RuntimeError("SHOP_CHECK_EVIDENCE_PENDING")
    elif incomplete:
        raise RuntimeError("SHOP_CHECK_UPSTREAM_UNAVAILABLE")


async def recover_pending_shop_tail(
    tick_no: int, *, reserve_scheduled_phase: bool = True,
    queued_runtime: bool = False,
) -> dict[str, int]:
    """Recover unresolved Shop orders without marking client submission.

    Called only from scheduled maintenance, which owns the legacy
    guard. The independent provider guard is held for one bounded
    network pass. No provider coverage or phase dispatch is advanced.
    """
    now = datetime.now(UTC)
    async with db_session() as db:
        rows = (
            await payment_intents_crud.read_shop_recovery_batch(
                db,
                {
                    "cutoff": now - FINANCIAL_EXECUTION_WINDOW,
                    "tick_no": tick_no,
                    "limit": _RECOVERY_TARGET_LIMIT,
                },
            )
        ).mappings().all()
    if queued_runtime:
        from app.crud.ton_verification_jobs_crud import enqueue

        added = 0
        async with db_session() as db:
            for row in rows:
                if _submission_target(row) is not None:
                    added += int(await enqueue(
                        db, kind='shop_submission',
                        reference=str(row['id']), priority=10,
                    ))
            await db.commit()
        return {'targets': len(rows), 'queued': added}
    targets = tuple(
        target for row in rows
        if (target := _submission_target(row)) is not None
    )
    if not targets:
        return {}
    stats = {"targets": len(targets)}
    epoch = int(now.timestamp())
    if reserve_scheduled_phase:
        if epoch % PHASE_SEC["toncenter"] == 0:
            return {**stats, "scheduled_due": 1}
        provider: Provider = (
            "toncenter"
            if epoch % PERIOD_SEC < PHASE_SEC["toncenter"]
            else "tonapi"
        )
    else:
        # Isolated TEST has no broad provider jobs to reserve a phase.
        provider = "toncenter" if tick_no % 2 else "tonapi"
    scope = ProviderScope(
        get_settings().TON_NETWORK,
        provider,
        targets[0].receiver,
        "native",
    )
    async with db_session() as guard_db:
        guard = await maintenance.try_ton_advisory_lock(
            guard_db, *scope.advisory_keys
        )
        if not guard.scalar_one():
            return {**stats, "provider_busy": 1}
        try:
            async with asyncio.timeout(PHASE_RESERVE_SEC):
                outcomes, matched, incomplete = (
                    await _targeted_provider_batch(targets, provider)
                )
            stats["matched"] = matched
            stats.update(outcomes)
            if outcomes.get("unresolved"):
                stats["error_retry"] = (
                    stats.get("error_retry", 0)
                    + outcomes["unresolved"]
                )
            if incomplete:
                stats["error_network_retry"] = (
                    stats.get("error_network_retry", 0) + 1
                )
        except TimeoutError:
            stats["error_network_retry"] = 1
        except asyncio.CancelledError:
            raise
        except Exception:
            stats["error_network_retry"] = 1
            logger.warning("Scheduled Shop recovery unavailable")
    return stats


async def check_shop_submission(
    *, global_id: str, intent_id: int
) -> Literal["pending", "terminal"]:
    owner = global_id_to_database(parse_global_id(global_id))
    state, target = await _record_submission(owner, intent_id)
    if state == "terminal":
        return "terminal"
    if target is None:
        return "pending"

    from app.services.ton_verification_dispatcher import dispatch_once

    await dispatch_once(
        wait_for=("shop_submission", str(intent_id)),
        kinds=("deposit_submission", "shop_submission"),
    )
    async with db_session() as db:
        row = (
            await payment_intents_crud.read_intent_status(
                db, {"global_id": owner, "iid": intent_id}
            )
        ).mappings().first()
        if row is not None and row["status"] != "PENDING":
            return "terminal"
    return "pending"


async def verify_queued_shop_submission(
    intent_id: int, provider: Provider, *, interactive: bool = True,
) -> bool:
    """Verify an internal canonical Shop reference, with one selected SDK."""
    async with db_session() as db:
        row = (await payment_intents_crud.read_queued_shop_submission(
            db, intent_id,
        )).mappings().first()
        if row is None:
            return False
        if row["order_status"] != "PENDING" or row["status"] not in (
            "PENDING", "EXPIRED",
        ):
            return True
        if row["expires_at"] <= datetime.now(UTC) - FINANCIAL_EXECUTION_WINDOW:
            # No longer eligible under the existing recovery contract.
            return True
        owner = int(row["global_id"])
        target = _submission_target(row)
    if target is None:
        return False
    scope = ProviderScope(
        get_settings().TON_NETWORK, provider, target.receiver, "native"
    )
    async with db_session() as lock_db:
        if not (await maintenance.try_ton_advisory_lock(
            lock_db, *scope.advisory_keys
        )).scalar_one():
            return False
        attempt_id = None
        if interactive:
            async with db_session() as db:
                admitted = await maintenance.admit_shop_submission_check(
                    db, {"owner": owner, "iid": str(intent_id)}
                )
                attempt_id = admitted.scalar_one_or_none()
                if attempt_id is None:
                    return False
                await db.commit()
        started = time.perf_counter()
        error = None
        try:
            async with asyncio.timeout(_SUBMISSION_TIMEOUT_SEC):
                await _targeted_provider_check(
                    target, provider, interactive=interactive,
                )
        except TimeoutError:
            error = "SHOP_CHECK_TIMEOUT"
        except asyncio.CancelledError:
            raise
        except Exception:
            error = "SHOP_CHECK_UPSTREAM_UNAVAILABLE"
            logger.warning("Shop payment check unavailable")
        if attempt_id is not None:
            async with db_session() as db:
                await maintenance.finish_shop_submission_check(
                    db,
                    {"id": attempt_id, "status": "error" if error else "ok",
                     "error_text": error,
                     "duration": int(time.perf_counter() - started)},
                )
                await db.commit()

    async with db_session() as db:
        row = (await payment_intents_crud.read_queued_shop_submission(
            db, intent_id,
        )).mappings().first()
        return bool(row is not None and (
            row["order_status"] != "PENDING"
            or row["status"] not in ("PENDING", "EXPIRED")
        ))
