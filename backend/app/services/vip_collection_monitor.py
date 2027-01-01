"""One collection observation per existing NFT scheduler tick.

Stage public observations, then qualify finite positive periods in a
separate transaction. Neither step switches legacy financial rates.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.core.config_core import get_settings
from app.core.ton_provider_credentials import resolve_ton_provider_key
from app.crud import scheduler_maintenance_crud as progress_crud
from app.crud import vip_registry_crud as crud
from app.domain.finance.ton_assets import TON_MAINNET
from app.integrations.vip_collection_api import (
    SnapshotItem,
    read_collection,
)
from sqlalchemy.ext.asyncio import AsyncSession

PROGRESS_KEY = "scheduler.vip_collection.observation"
BINDING_BOOTSTRAP_KEY = "scheduler.vip_binding_history.bootstrap"
# Replay one day for delayed indexer updates. This is an observation
# cursor,
# not a proof of complete historical coverage or finality.
OVERLAP_SECONDS = 86400


def _progress(raw: str | None) -> int:
    if raw is None:
        return 0
    state = json.loads(raw)
    value = state.get("observed_through")
    if (
        state.get("kind") != "observation_only"
        or type(value) is not int
        or value < 0
    ):
        raise ValueError("invalid collection observation cursor")
    return value


async def observe_collection(
    db: AsyncSession,
    *,
    inventory_evidence: list[tuple[tuple[SnapshotItem, ...], str]]
    | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    if settings.TON_NETWORK != TON_MAINNET:
        raise RuntimeError("collection monitoring requires TON mainnet")
    raw = (
        await progress_crud.read_ton_provider_progress(db, PROGRESS_KEY)
    ).scalar_one_or_none()
    last_end = _progress(raw)
    end = int(datetime.now(UTC).timestamp())
    if last_end > end:
        raise ValueError("collection observation cursor in future")
    start = max(0, last_end - OVERLAP_SECONDS)
    # Release the read transaction before network I/O. This entry point
    # is only invoked with a dedicated scheduler session.
    await db.rollback()
    snapshots, events = await read_collection(
        api_key=await resolve_ton_provider_key("toncenter"),
        start_utime=start,
        end_utime=end,
    )
    if not await crud.try_collection_lock(db):
        return {"status": "busy", "financial_coverage": False}
    current_raw = (
        await progress_crud.read_ton_provider_progress(db, PROGRESS_KEY)
    ).scalar_one_or_none()
    if raw != current_raw:
        return {
            "status": "replay_required",
            "financial_coverage": False,
        }
    observed_at = datetime.now(UTC)
    current = await crud.current_rows(db)
    by_item = {row.nft_address: row for row in snapshots}
    if set(current) - set(by_item):
        raise ValueError(
            "existing collection item absent from snapshot"
        )
    old_transfers = await crud.transfer_rows(
        db, from_time=datetime.fromtimestamp(start, UTC)
    )
    financial_raw = (
        await progress_crud.read_ton_provider_progress(
            db,
            "scheduler.vip_collection.positive_periods",
        )
    ).scalar_one_or_none()
    financial_until = (
        datetime.fromisoformat(
            json.loads(financial_raw)["processed_until"]
        )
        if financial_raw is not None
        else None
    )
    by_event: dict[str, list] = {}
    for event in events:
        by_event.setdefault(event.nft_address, []).append(event)
    for item in snapshots:
        prior = current.get(item.nft_address)
        if prior is None:
            continue
        if (
            int(prior.tx_lt) > item.tx_lt
            or int(prior.nft_index) != item.nft_index
        ):
            raise ValueError("stale or conflicting collection snapshot")
        owner = prior.wallet_address
        last_time = None
        for event in sorted(
            by_event.get(item.nft_address, ()), key=lambda e: e.tx_lt
        ):
            if event.tx_lt <= prior.tx_lt:
                continue
            if (
                event.tx_lt > item.tx_lt
                or event.old_wallet_address != owner
                or (
                    last_time is not None
                    and event.effective_at < last_time
                )
            ):
                raise ValueError(
                    "incomplete collection ownership event chain"
                )
            owner, last_time = event.wallet_address, event.effective_at
        if owner != item.wallet_address:
            raise ValueError(
                "collection event chain does not reach snapshot"
            )
    close_ids: list[int] = []
    new_rows: list[dict[str, Any]] = []
    changed_wallets: set[str] = set()
    for item in snapshots:
        prior = current.get(item.nft_address)
        if prior is not None:
            if (
                int(prior.nft_index) != item.nft_index
                or int(prior.tx_lt) > item.tx_lt
            ):
                raise ValueError(
                    "stale or conflicting collection snapshot"
                )
            old_state = (
                prior.wallet_address,
                prior.reported_real_owner,
                prior.on_sale,
            )
            new_state = (
                item.wallet_address,
                item.reported_real_owner,
                item.on_sale,
            )
            if int(prior.tx_lt) == item.tx_lt:
                if old_state == new_state:
                    continue
                raise ValueError(
                    "snapshot conflict at identical logical time"
                )
            # Preserve the highest observed LT even when ownership is
            # unchanged (e.g. A -> B -> A between collection snapshots).
            # Otherwise a later stale provider response can regress
            # state.
            close_ids.append(prior.id)
            if old_state != new_state:
                changed_wallets.add(prior.wallet_address)
                changed_wallets.add(item.wallet_address)
        else:
            changed_wallets.add(item.wallet_address)
        new_rows.append(
            {
                "nft_address": item.nft_address,
                "nft_index": item.nft_index,
                "wallet_address": item.wallet_address,
                "reported_real_owner": item.reported_real_owner,
                "on_sale": item.on_sale,
                "source": "snapshot",
                "tx_lt": item.tx_lt,
                "tx_hash": None,
                "old_wallet_address": None,
                "effective_at": None,
                "observed_at": observed_at,
                "superseded_at": None,
            }
        )
    event_count = 0
    late_events: list[dict[str, Any]] = []
    for event in events:
        matched_item = by_item.get(event.nft_address)
        if matched_item is None:
            raise ValueError(
                "transfer item is missing from collection snapshot"
            )
        item = matched_item
        if event.tx_lt > item.tx_lt:
            raise ValueError("snapshot predates transfer observation")
        old = old_transfers.get((event.nft_address, event.tx_lt))
        if old is not None:
            if (
                old.tx_hash,
                old.old_wallet_address,
                old.wallet_address,
                old.effective_at,
            ) != (
                event.tx_hash,
                event.old_wallet_address,
                event.wallet_address,
                event.effective_at,
            ):
                raise ValueError("conflicting transfer replay")
            continue
        evidence = {
            "nft_address": event.nft_address,
            "nft_index": item.nft_index,
            "wallet_address": event.wallet_address,
            "reported_real_owner": None,
            "on_sale": None,
            "source": "transfer",
            "tx_lt": event.tx_lt,
            "tx_hash": event.tx_hash,
            "old_wallet_address": event.old_wallet_address,
            "effective_at": event.effective_at,
            "observed_at": observed_at,
            "superseded_at": None,
        }
        new_rows.append(evidence)
        if (
            financial_until is not None
            and event.effective_at < financial_until
        ):
            late_events.append(evidence)
        event_count += 1
    bootstrap = (
        await progress_crud.read_ton_provider_progress(
            db,
            BINDING_BOOTSTRAP_KEY,
        )
    ).scalar_one_or_none()
    if late_events:
        if bootstrap is None:
            raise ValueError(
                
                    'late collection event requires historical '
                    'reconciliation'
                
            )
        marker = json.loads(bootstrap)
        if marker.get("kind") != "prospective_binding_history":
            raise ValueError("invalid VIP binding bootstrap")
        if not await crud.try_binding_history_finalization_lock(db):
            return {
                "status": "binding_history_busy",
                "financial_coverage": False,
            }
    await crud.supersede(db, close_ids, observed_at)
    await crud.stage_evidence(db, new_rows)
    late_result = None
    if late_events:
        if financial_until is None:
            raise ValueError("late event without financial boundary")
        late_result = await crud.reconcile_late_positive_history(
            db,
            start=datetime.fromisoformat(marker["completed_at"]),
            end=financial_until,
            observed_through=datetime.fromtimestamp(end, UTC),
            late_events=late_events,
        )
        # Evidence, derived history, audit and observation CAS commit
        # together.
        await progress_crud.insert_ton_candidate_diagnostic(
            db,
            {
                "task_name": "vip_late_evidence_reconcile",
                "status": "success",
                "error_text": None,
                "duration": 0,
                "payload": json.dumps(
                    {
                        "event_hashes": [
                            row["tx_hash"] for row in late_events
                        ],
                        "financial_until": financial_until.isoformat(),
                        **late_result,
                    },
                    sort_keys=True,
                ),
            },
        )
    seeded_bindings = 0
    if bootstrap is None:
        seeded_bindings = await crud.bootstrap_verified_bindings(db)
        marker = json.dumps(
            {
                "kind": "prospective_binding_history",
                "completed_at": datetime.now(UTC).isoformat(),
                "inserted": seeded_bindings,
            },
            sort_keys=True,
        )
        if not await progress_crud.compare_set_ton_provider_progress(
            db,
            BINDING_BOOTSTRAP_KEY,
            None,
            marker,
        ):
            raise RuntimeError("binding bootstrap progress conflict")
    direct_candidates = await crud.current_direct_vip_global_ids(db)
    next_raw = json.dumps(
        {
            "kind": "observation_only",
            "observed_through": end,
            "event_feed_checked": True,
            "snapshot_at": observed_at.isoformat(),
            "items": len(snapshots),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    if not await progress_crud.compare_set_ton_provider_progress(
        db, PROGRESS_KEY, raw, next_raw
    ):
        raise RuntimeError("collection observation progress conflict")
    if inventory_evidence is not None:
        inventory_evidence.append((snapshots, next_raw))
    return {
        "status": "observed",
        "items": len(snapshots),
        "transfers": len(events),
        "new_transfers": event_count,
        "changed_wallets": len(changed_wallets),
        "direct_vip_candidates": len(direct_candidates),
        "bootstrapped_bindings": seeded_bindings,
        "financial_coverage": False,
        "late_transfers": len(late_events),
        "late_owners_reconciled": late_result["owners_changed"]
        if late_result
        else 0,
    }


def _inventory_failure(exc: Exception) -> dict[str, Any]:
    (
        'Report bounded failure codes only, never provider response '
        'data.'
    )
    from app.services.nft_check_service import NftCheckError

    failure: dict[str, Any] = {
        "status": "unavailable",
        "error": type(exc).__name__,
        "reason": "unknown",
    }
    if not isinstance(exc, NftCheckError):
        return failure
    reasons = {
        "Collection observation missing": "observation_missing",
        "Incomplete collection observation": "snapshot_incomplete",
        "Invalid collection observation": "observation_invalid",
        "Invalid collection number metadata page": "metadata_page",
        "Invalid collection metadata item": "metadata_item",
        "Duplicate collection metadata item": "duplicate_item",
        "Collection number candidates changed": "candidates_changed",
        (
            'VIP collection membership is unverified'
        ): "membership_unverified",
        (
            'VIP item owner or collection is inconsistent'
        ): "owner_collection_mismatch",
        (
            'VIP NFT Number metadata is missing or ambiguous'
        ): "number_invalid",
        "Ambiguous VIP number ownership": "number_duplicate",
        (
            'Collection metadata pagination budget exhausted'
        ): "pagination_budget",
        "Incomplete collection number metadata": "metadata_incomplete",
        "Collection number observation busy": "observation_busy",
        (
            'Collection Admin NFT configuration changed'
        ): "admin_config_changed",
    }
    message = str(exc)
    if message in reasons:
        failure["reason"] = reasons[message]
    elif message.startswith("Ошибка TON API:"):
        failure["reason"] = "provider_request"
        response = getattr(exc.__cause__, "response", None)
        status = getattr(response, "status_code", None)
        if type(status) is int and 100 <= status <= 599:
            failure["http_status"] = status
    else:
        failure["reason"] = "unclassified_nft_error"
    return failure


async def run_once() -> dict[str, Any]:
    from app.core.database_core import db_session

    # Local eligibility does not depend on the TON provider or rollout
    # gate.
    # Commit separately so an upstream outage cannot undo a valid
    # revocation.
    async with db_session() as db:
        try:
            revoked = await crud.reconcile_unbound_vip_batch(db)
            await db.commit()
        except BaseException:
            await db.rollback()
            raise

    async with db_session() as db:
        try:
            inventory_evidence: list[
                tuple[tuple[SnapshotItem, ...], str]
            ] = []
            result = await observe_collection(
                db, inventory_evidence=inventory_evidence
            )
            result["unbound_vip_revoked"] = revoked
            if result.get("status") == "observed":
                result[
                    "registry_status_changed"
                ] = await crud.reconcile_registry_vip_status(db)
            await db.commit()
            if result.get("status") == "observed":
                # Separate transaction: qualification failure must not
                # erase
                # successful observation or binding bootstrap.
                from app.services.vip_positive_periods_service import (
                    run_once as qualify_once,
                )

                try:
                    result["positive_periods"] = await qualify_once()
                except Exception as exc:
                    result["positive_periods"] = {
                        "status": "unqualified",
                        "error": type(exc).__name__,
                    }
            if result.get("status") == "observed":
                # This common path serves both TEST and RELEASE. A
                # metadata
                # failure cannot undo ownership or financial
                # qualification.
                from app.services.nft_check_service import (
                    refresh_collection_number_inventory,
                )

                try:
                    snapshots, observation = inventory_evidence[0]
                    created = await refresh_collection_number_inventory(
                        db,
                        snapshots=snapshots,
                        observation=observation,
                    )
                    await db.commit()
                    result["inventory"] = {
                        "status": "observed",
                        "created_rows": created,
                    }
                except Exception as exc:
                    await db.rollback()
                    result["inventory"] = _inventory_failure(exc)
                if inventory_evidence:
                    snapshot = inventory_evidence[0][0]
                    numbers = [
                        item.number
                        for item in snapshot
                        if item.number is not None
                    ]
                    result["inventory"].update(
                        {
                            "explicit_numbers": len(numbers),
                            "missing_numbers": sum(
                                i.number_status == "missing"
                                for i in snapshot
                            ),
                            "invalid_numbers": sum(
                                i.number_status == "invalid"
                                for i in snapshot
                            ),
                            "duplicate_numbers": len(numbers)
                            - len(set(numbers)),
                        }
                    )
            return result
        except BaseException:
            await db.rollback()
            raise
