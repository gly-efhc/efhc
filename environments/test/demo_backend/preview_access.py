"""TEST-only authenticated Global ID Admin gate (no public preview bypass).

The private TEST allowlist is never an identity proof. Each Admin route
requires the exact verified native Telegram session, or a server-issued
synthetic guest/operator session with its live matching lease.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database_core import fastapi_db_dependency
from app.deps import VerifiedAdminPrincipal, require_admin_or_nft_or_key
from app.identity.auth_errors import AuthSessionNotActive, InvalidAuthRuntimeInput
from demo_backend.auth_adapter import authenticate_native_session
from app.services.admin.admin_rbac import AdminRole
from demo_backend.account_guards import is_safe_synthetic_account
from demo_backend.config import DemoConfig
from demo_backend.env_admin import current_test_admin
from demo_backend.session_store import DemoSessionStore


async def test_admin_lease_active(
    db: AsyncSession, global_id: str, digest: str | None,
    *, allow_reserved_quarantine: bool = False,
) -> bool:
    """An exact, unexpired lease is mandatory for every scope.

    Quarantine controls *new guest allocation* and unsafe TEST reset.
    An ENV-reserved Admin with their existing matching lease remains usable.
    The caller may set the exception ONLY after server-side ENV/scope checks.
    """
    if not digest:
        return False
    row = (await db.execute(text("""
        SELECT EXISTS(
            SELECT 1 FROM efhc_test.guest_leases l
            WHERE l.global_id=:gid AND l.token_hash=:digest
              AND l.expires_at > now()
              AND (CAST(:allow_reserved_quarantine AS boolean) OR NOT EXISTS(
                SELECT 1 FROM efhc_test.guest_slot_quarantine q
                WHERE q.global_id=l.global_id
              ))
        )
    """), {
        "gid": int(global_id), "digest": digest,
        "allow_reserved_quarantine": allow_reserved_quarantine,
    })).scalar_one()
    return bool(row)


def native_test_admin_id(context, config: DemoConfig) -> int | None:
    """Only a verified native Telegram session for an explicitly listed new account."""
    gid = int(context.global_id.value)
    if (
        config.genesis_mode
        and 16_000 < gid <= 9_999_999_999
        and f"{gid:010d}" in config.admin_global_ids
        and context.session_id is not None
        and context.provider.value == "telegram"
        and str(context.provider_subject).isascii()
        and str(context.provider_subject).isdigit()
    ):
        return gid
    return None


def install_preview_admin(app, sessions: DemoSessionStore, config: DemoConfig) -> None:
    """Install on isolated demo ASGI app; production deps remain untouched."""

    async def test_admin(
        request: Request,
        db: Annotated[AsyncSession, Depends(fastapi_db_dependency)],
    ) -> VerifiedAdminPrincipal:
        header = request.headers.get("authorization", "")
        bearer = header[7:] if header.startswith("Bearer ") else ""
        session = sessions.get(bearer)
        if session is None:
            if not bearer:
                raise HTTPException(status_code=403, detail="TEST_ADMIN_SESSION_REQUIRED")
            try:
                context = await authenticate_native_session(bearer)
            except (AuthSessionNotActive, InvalidAuthRuntimeInput, ValueError):
                raise HTTPException(status_code=403, detail="TEST_ADMIN_SESSION_REQUIRED") from None
            gid = native_test_admin_id(context, config)
            if gid is None or current_test_admin() != gid:
                raise HTTPException(status_code=403, detail="TEST_ADMIN_GLOBAL_ID_NOT_ALLOWED")
            request.state.efhc_test_admin_global_id = gid
            return VerifiedAdminPrincipal(
                global_id=gid, admin_id=0, role=AdminRole.SUPERADMIN,
                is_admin=True, auth_source="env_global_id_test_native_telegram",
            )
        if session.scope not in {"guest", "operator"}:
            raise HTTPException(status_code=403, detail="TEST_ADMIN_SESSION_REQUIRED")
        if (
            not config.genesis_mode
            or not 3001 <= int(session.global_id) <= 4000
            or session.global_id not in config.admin_global_ids
            or current_test_admin() != int(session.global_id)
        ):
            raise HTTPException(status_code=403, detail="TEST_ADMIN_GLOBAL_ID_NOT_ALLOWED")
        if not await is_safe_synthetic_account(db, session.global_id):
            raise HTTPException(status_code=403, detail="TEST_ADMIN_IDENTITY_INVALID")
        if not await test_admin_lease_active(
            db, session.global_id, session.lease_hash,
            allow_reserved_quarantine=True,
        ):
            raise HTTPException(status_code=403, detail="TEST_ADMIN_LEASE_INVALID")
        request.state.efhc_test_admin_global_id = int(session.global_id)
        return VerifiedAdminPrincipal(
            global_id=int(session.global_id),
            admin_id=0,
            role=AdminRole.SUPERADMIN,
            is_admin=True,
            auth_source="env_global_id_test_guest_lease",
        )

    app.dependency_overrides[require_admin_or_nft_or_key] = test_admin
