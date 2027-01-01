"""Owner credential rotation and actual read-only provider health."""
from __future__ import annotations

import asyncio
import hmac
import json
from datetime import UTC, datetime
from typing import cast

from app.core.database_core import db_session
from app.core.logging_core import remember_runtime_secret
from app.core.ton_request_admission import ProviderCooldownActive
from app.core.ton_provider_credentials import (
    TonCredential, TonCredentialError, credential_health_revision,
    encrypt_key, encryption_available, read_credential, validate_key,
)
from app.crud import ton_provider_credentials_crud as crud
from app.domain.ton_provider_schedule import Provider
from app.integrations.ton_sdk_evidence import masterchain_head_seqno
from app.integrations.ton_sdk_transport import (
    open_tonapi_reader, open_toncenter_reader,
)
from app.schemas.admin.admin_ton_credentials_schemas import (
    CredentialStatus, ProviderCredentialOut, TonCredentialsOut,
)
from app.services.admin.admin_notifications import AdminNotifier
from sqlalchemy.ext.asyncio import AsyncSession


_FAILURES = {
    "access_error", "rate_limit", "timeout", "network_error",
    "invalid_response", "unavailable",
}
# Only key/configuration problems require an OWNER action. Temporary
# throttling and connectivity failures remain visible in ADMIN.
_OWNER_ACTIONABLE = {"access_error", "not_configured", "unavailable"}


async def _probe(provider: Provider, api_key: str) -> CredentialStatus:
    if not api_key:
        return "not_configured"
    remember_runtime_secret(api_key)
    opener = (
        open_tonapi_reader if provider == "tonapi"
        else open_toncenter_reader
    )
    try:
        async with asyncio.timeout(9):
            async with opener(
                network="mainnet", api_key=api_key, timeout=8.0,
            ) as reader:
                page = await reader.masterchain_head()
                masterchain_head_seqno(
                    provider, page, network="mainnet"
                )
        return "working"
    except ProviderCooldownActive:
        raise
    except TimeoutError:
        return "timeout"
    except Exception as exc:
        # The pinned SDKs expose numeric HTTP status. Never copy error
        # text, raw response, headers or credential into returned data.
        code = getattr(exc, "status", None)
        if code in (401, 403):
            return "access_error"
        if code == 429:
            return "rate_limit"
        if code == 504 or isinstance(exc.__cause__, TimeoutError):
            return "timeout"
        if isinstance(exc, ValueError):
            return "invalid_response"
        if type(exc).__name__ in (
            "TONAPIValidationError", "ToncenterValidationError",
        ):
            return "invalid_response"
        return "network_error"


async def _checked_probe(
    provider: Provider, api_key: str,
) -> tuple[CredentialStatus, datetime]:
    try:
        state = await _probe(provider, api_key)
        return state, datetime.now(UTC)
    except ProviderCooldownActive as exc:
        # Reuse factual 429 evidence, not the time of a blocked request.
        return "rate_limit", exc.observed_at


def _decode_health(raw: str | None) -> dict:
    try:
        value = json.loads(raw or "{}")
        if isinstance(value, dict):
            return value
    except (ValueError, TypeError):
        pass
    return {}


def _saved_state(
    raw: str | None, revision: str | None,
) -> tuple[CredentialStatus, datetime | None]:
    saved = _decode_health(raw)
    allowed = _FAILURES | {"working", "unchecked", "not_configured"}
    if revision is None or saved.get("revision") != revision:
        return "unchecked", None
    try:
        state = saved["status"]
        if state not in allowed:
            return "unchecked", None
        at = datetime.fromisoformat(saved["checked_at"])
        if at.utcoffset() is None:
            return "unchecked", None
        return cast(CredentialStatus, state), at
    except (KeyError, TypeError, ValueError):
        return "unchecked", None


def _view(
    credential: TonCredential | None,
    state: CredentialStatus, checked_at: datetime | None,
) -> ProviderCredentialOut:
    if credential is None:
        return ProviderCredentialOut(
            source="unavailable", configured=None, connected=None,
            status="unavailable", checked_at=None, updated_at=None,
        )
    if not credential.api_key:
        state, checked_at = "not_configured", None
    return ProviderCredentialOut(
        source=credential.source, configured=bool(credential.api_key),
        connected=True if state == "working" else (
            False if state in _FAILURES else None
        ),
        status=state, checked_at=checked_at,
        updated_at=credential.updated_at,
    )


async def _save_health(
    db: AsyncSession, provider: Provider, revision: str | None,
    state: CredentialStatus, at: datetime,
) -> int | None:
    if revision is None:
        return None
    await crud.lock_health(db, provider)
    old = _decode_health(await crud.read_health(db, provider))
    try:
        if (old.get("revision") == revision
                and datetime.fromisoformat(old["checked_at"]) >= at):
            return None
    except (KeyError, TypeError, ValueError):
        pass
    previous = old.get("status")
    if not isinstance(previous, str):
        previous = None
    # Legacy health records already alerted on actionable transitions.
    # Keep that latch across transient failures for the same key, so
    # access_error -> rate_limit -> access_error does not spam OWNER.
    alerted = old.get("owner_alerted_status", previous)
    if (
        old.get("revision") != revision
        or not isinstance(alerted, str)
        or alerted not in _OWNER_ACTIONABLE
    ):
        alerted = None
    if state == "working":
        alerted = None
    deliver_owner = state in _OWNER_ACTIONABLE and state != alerted
    if deliver_owner:
        alerted = state
    await crud.write_health(db, provider, json.dumps({
        "revision": revision, "status": state,
        "checked_at": at.isoformat(),
        "owner_alerted_status": alerted,
    }, separators=(",", ":")))
    alert_states = _FAILURES | {"not_configured"}
    transition = previous != state and (
        previous in alert_states or state in alert_states
    )
    if not transition and not deliver_owner:
        return None
    # Keep the durable ADMIN register for actual status changes. Only
    # eligible actionable notification IDs may leave via Telegram.
    notification_id = await AdminNotifier.notify_generic(
        db, event="TON_PROVIDER_HEALTH_CHANGED",
        message="Проверка доступа TON",
        payload_json=json.dumps({
            "provider": provider, "status": state,
            "checked_at": at.isoformat(),
        }, separators=(",", ":")),
        send_telegram=False,
    )
    return notification_id if deliver_owner else None


async def _deliver(
    notification_id: int | None, provider: Provider,
    state: CredentialStatus,
) -> None:
    if notification_id is None or state not in _OWNER_ACTIONABLE:
        return
    await AdminNotifier.send_owner_telegram_after_commit(
        notification_id=notification_id,
        event="TON_PROVIDER_HEALTH_CHANGED",
        message=(
            ("TON API" if provider == "tonapi" else "TON Center") + ": "
            + {
                    "access_error": "Ошибка доступа. Проверьте API-ключ.",
                    "unavailable": (
                        "Ключ недоступен. Проверьте настройки хранения."
                    ),
                    "not_configured": "Ключ не настроен. Укажите API-ключ.",
                }[state]
        ),
    )


async def _resolve(
    db: AsyncSession, provider: Provider, *, present: bool,
) -> TonCredential | None:
    try:
        return await read_credential(db, provider, present=present)
    except TonCredentialError:
        return None


async def _record_checked(
    db: AsyncSession, provider: Provider, credential: TonCredential,
    state: CredentialStatus, at: datetime,
) -> bool:
    # A late result for a replaced key must not become current health.
    await crud.lock_health(db, provider)
    present = await crud.storage_present(db)
    current = await _resolve(db, provider, present=present)
    if (
        current is None
        or current.source != credential.source
        or current.updated_at != credential.updated_at
        or not hmac.compare_digest(current.api_key, credential.api_key)
    ):
        await db.rollback()
        return False
    revision = credential_health_revision(provider, current)
    notification_id = await _save_health(
        db, provider, revision, state, at
    )
    await db.commit()
    await _deliver(notification_id, provider, state)
    return True


async def read_status(
    db: AsyncSession, *, check: bool = False,
) -> TonCredentialsOut:
    present = await crud.storage_present(db)
    providers: tuple[Provider, ...] = ("tonapi", "toncenter")
    credentials = {
        provider: await _resolve(db, provider, present=present)
        for provider in providers
    }
    saved = {
        provider: await crud.read_health(db, provider)
        for provider in providers
    }
    # No work DB transaction held during network I/O.
    await db.rollback()

    async def view(provider: Provider) -> ProviderCredentialOut:
        credential = credentials[provider]
        if credential is None:
            return _view(None, "unavailable", None)
        if check and credential.api_key:
            state, at = await _checked_probe(provider, credential.api_key)
            if await _record_checked(
                db, provider, credential, state, at,
            ):
                return _view(credential, state, at)
            # An overlapping save superseded this read.
            fresh = await _resolve(db, provider, present=present)
            if fresh is None:
                return _view(None, "unavailable", None)
            revision = credential_health_revision(provider, fresh)
            raw = await crud.read_health(db, provider)
            return _view(fresh, *_saved_state(raw, revision))
        revision = credential_health_revision(provider, credential)
        return _view(
            credential, *_saved_state(saved[provider], revision)
        )

    return TonCredentialsOut(
        editable=present and encryption_available(),
        tonapi=await view("tonapi"), toncenter=await view("toncenter"),
    )


async def replace_key(
    db: AsyncSession, provider: Provider, api_key: str,
) -> ProviderCredentialOut:
    key = validate_key(api_key)
    remember_runtime_secret(key)
    if not await crud.storage_present(db):
        raise TonCredentialError("TON_CREDENTIAL_STORAGE_UNAVAILABLE")
    ciphertext = encrypt_key(provider, key)
    await db.rollback()
    state, at = await _checked_probe(provider, key)
    if state != "working":
        raise TonCredentialError(
            "TON_CREDENTIAL_CONNECTION_" + state.upper()
        )
    # Serialize the credential+health transaction against a late check.
    await crud.lock_health(db, provider)
    updated = await crud.replace_credential(db, provider, ciphertext)
    active = TonCredential(key, "override", updated)
    notification_id = await _save_health(
        db, provider, credential_health_revision(provider, active),
        "working", at,
    )
    await db.commit()
    await _deliver(notification_id, provider, "working")
    return _view(active, "working", at)


async def check_failed_provider_slot(
    provider: Provider, slot: int,
) -> None:
    """Only called following an existing confirmed provider failure."""
    async with db_session() as db:
        if not await crud.admit_health_slot(db, provider, slot):
            return
        present = await crud.storage_present(db)
        credential = await _resolve(db, provider, present=present)
        await db.commit()
        if credential is None or not credential.api_key:
            state: CredentialStatus = (
                "unavailable" if credential is None
                else "not_configured"
            )
            at = datetime.now(UTC)
            notification_id = await _save_health(
                db, provider, state, state, at
            )
            await db.commit()
            await _deliver(notification_id, provider, state)
            return
        state, at = await _checked_probe(provider, credential.api_key)
        await _record_checked(
            db, provider, credential, state, at
        )


async def record_working_provider_pass(
    provider: Provider, api_key: str,
) -> None:
    """Use verified masterchain response; no new network I/O."""
    if not api_key:
        return
    async with db_session() as db:
        present = await crud.storage_present(db)
        credential = await _resolve(db, provider, present=present)
        if credential is None or not hmac.compare_digest(
            credential.api_key, api_key
        ):
            return
        await _record_checked(
            db, provider, credential, "working", datetime.now(UTC),
        )


async def check_missed_provider_slot(
    provider: Provider, slot: int,
) -> None:
    """Confirm a coalesced due slot had no persistent dispatch."""
    from app.core.config_core import get_settings
    from app.crud.scheduler_maintenance_crud import (
        read_ton_provider_progress,
    )
    from app.domain.ton_provider_schedule import ProviderScope
    from app.lib.ton_address import canonicalize_ton_address

    cfg = get_settings()
    if not cfg.TON_MAIN_WALLET:
        return
    scope = ProviderScope(
        cfg.TON_NETWORK, provider,
        canonicalize_ton_address(cfg.TON_MAIN_WALLET), "native",
    )
    async with db_session() as db:
        result = await read_ton_provider_progress(
            db, scope.key + ".dispatch"
        )
        value = result.scalar_one_or_none()
        if value is not None and int(value) >= slot:
            return
    await check_failed_provider_slot(provider, slot)
