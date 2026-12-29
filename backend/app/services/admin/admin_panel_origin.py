"""Resolve only original, server-recorded panel purchase provenance."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from typing import Any

from app.crud.admin import admin_panel_protective_crud as crud
from app.lib.time import utcnow
from app.models.panels_models import Panel
from sqlalchemy.ext.asyncio import AsyncSession


def _metadata(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return {}
    return raw if isinstance(raw, dict) else {}


def _positive_integer(value: Any) -> int | None:
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        number = int(value)
        return number if number > 0 else None
    return None


def classify_admin_origins(panels: list[Panel], rows: list[Any]) -> set[int]:
    """Repeated debit legs may share one initial purchase key; conflicting evidence denies."""
    targets = {(int(p.global_id), int(p.id)): str(p.public_id) for p in panels}
    evidence: dict[tuple[int, int], set[tuple[str, str, int | None]]] = defaultdict(set)
    invalid: set[tuple[int, int]] = set()
    for owner, raw in rows:
        meta = _metadata(raw)
        ids = meta.get("panels_created_ids")
        public_ids = meta.get("panels_public_ids")
        if not isinstance(ids, list):
            continue
        parsed_ids = [_positive_integer(value) for value in ids]
        for index, panel_id in enumerate(parsed_ids):
            if panel_id is None:
                continue
            target = (int(owner), panel_id)
            if target not in targets:
                continue
            key = meta.get("idempotency_key")
            source = meta.get("activation_source")
            actor = _positive_integer(meta.get("admin_actor_global_id"))
            if (
                meta.get("op_type") != "PANEL_CREATE"
                or _positive_integer(meta.get("global_id")) != target[0]
                or _positive_integer(meta.get("owner_global_id")) != target[0]
                or not isinstance(public_ids, list)
                or len(public_ids) != len(ids)
                or public_ids[index] != targets[target]
                or parsed_ids.count(panel_id) != 1
                or not isinstance(key, str)
                or not key.strip()
                or not isinstance(source, str)
            ):
                invalid.add(target)
                continue
            evidence[target].add((key, source, actor))
    allowed: set[int] = set()
    for target, candidates in evidence.items():
        if target in invalid or len(candidates) != 1:
            continue
        _, source, actor = next(iter(candidates))
        if source == "admin_user_ops" and actor is not None:
            allowed.add(target[1])
    return allowed


async def load_admin_panel_origins(db: AsyncSession, panels: list[Panel]) -> set[int]:
    if not panels:
        return set()
    owners = sorted({int(panel.global_id) for panel in panels})
    rows = (await crud.read_initial_activation_metadata(db, owners)).fetchall()
    return classify_admin_origins(panels, list(rows))


def panel_lifecycle_eligible(panel: Panel, *, activate: bool, now: datetime | None = None) -> bool:
    """Ordinary expiry/archive is never recoverable through the protective contour."""
    current = now or utcnow()
    meta = _metadata(panel.meta)
    dead = meta.get("protectively_voided") is True
    if (
        panel.is_archived or panel.archived_at is not None
        or panel.expires_at is None or panel.expires_at <= current
    ):
        return False
    if not activate:
        return panel.is_active and not dead
    if panel.is_active or not dead or meta.get("dead_state") != "admin_protective_deactivation":
        return False
    events = meta.get("protective_events")
    if not isinstance(events, list) or not events or not isinstance(events[-1], dict):
        return False
    last = events[-1]
    prior = last.get("previous_lifecycle")
    return bool(
        last.get("op") == "protective_deactivate"
        and isinstance(last.get("idempotency_key"), str)
        and last["idempotency_key"].strip()
        and _positive_integer(last.get("actor_global_id")) is not None
        and last.get("at") == meta.get("protectively_voided_at")
        and _positive_integer(last.get("actor_global_id"))
        == _positive_integer(meta.get("protectively_voided_by"))
        and isinstance(prior, dict)
        and prior.get("is_active") is True
        and prior.get("is_archived") is False
        and prior.get("expires_at") == panel.expires_at.isoformat()
    )
