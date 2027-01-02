"""Owner backup API; privileged storage stays behind the fixed UDS."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from typing import Annotated, Any, Literal, Self, TypeVar

import httpx
from app.deps import get_db, require_admin
from app.services.admin.admin_logging import AdminLogger
from app.services.admin.admin_rbac import (
    RBAC,
    AdminAuthError,
    AdminRole,
    AdminUser,
)
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask

router = APIRouter(prefix="/admin/backups", tags=["admin:backups"])

# The isolated TEST entrypoint may explicitly install its non-sensitive
# download broker. Production has no demo adapter and never falls back.
_demo_broker_factory: Callable[[], httpx.AsyncClient] | None = None


def install_demo_backup_broker(factory: Callable[[], httpx.AsyncClient]) -> None:
    from app.core.config_core import get_settings

    global _demo_broker_factory
    if (get_settings().env_normalized != "local"
            or os.environ.get("EFHC_DEMO_ENABLED", "").strip().lower()
            not in {"1", "true", "yes", "on"}
            or factory.__module__ != "demo_backend.backup_demo"
            or _demo_broker_factory is not None):
        raise RuntimeError("BACKUP_DEMO_INSTALL_FORBIDDEN")
    _demo_broker_factory = factory


def _demo_backup_enabled() -> bool:
    return _demo_broker_factory is not None

_UUID = (
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-"
    r"[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
_BACKUP = (
    r"^efhc-recovery-[0-9]{8}T[0-9]{6}Z-"
    r"[a-zA-Z0-9]{1,80}\.tar\.gz\.enc$"
)
UuidString = Annotated[str, Field(pattern=_UUID)]
BackupId = Annotated[str, Field(pattern=_BACKUP)]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Size = Annotated[int, Field(ge=1, le=2**63 - 1)]
Kind = Literal["full", "database"]
_SAFE_HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "Accept-Ranges": "none",
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class BackupItem(StrictModel):
    id: BackupId
    created_at: str
    size_bytes: Size
    sha256: Digest

    @field_validator("created_at")
    @classmethod
    def aware_timestamp(cls, value: str) -> str:
        if len(value) > 40:
            raise ValueError("invalid timestamp")
        if datetime.fromisoformat(value).tzinfo is None:
            raise ValueError("timezone required")
        return value


class BackupJobRequest(StrictModel):
    kind: Kind
    backup_id: BackupId | None = None

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if (self.kind == "database") != (self.backup_id is not None):
            raise ValueError("invalid source")
        return self


class BackupJob(StrictModel):
    id: UuidString
    state: Literal["queued", "running", "ready", "failed"]
    kind: Kind
    backup_id: BackupId | None = None
    size_bytes: Size | None = None
    sha256: Digest | None = None
    filename: str | None = None
    error_code: Annotated[
        str, Field(pattern=r"^[A-Z0-9_]{1,80}$")
    ] | None = None

    @model_validator(mode="after")
    def check_artifact(self) -> Self:
        if self.state == "ready":
            if (
                self.backup_id is None
                or self.size_bytes is None
                or self.sha256 is None
                or self.filename is None
            ):
                raise ValueError("missing artifact")
            expected = (
                self.backup_id if self.kind == "full"
                else (
                    f"efhc-database-DEMO-{self.id}.tar.gz.enc"
                    if _demo_backup_enabled()
                    else f"efhc-database-{self.id}.tar.gz.enc"
                )
            )
            if self.filename != expected:
                raise ValueError("invalid artifact")
        elif self.filename is not None:
            raise ValueError("unexpected artifact")
        return self


class BrokerStatus(StrictModel):
    available: Literal[True]
    active_job: BackupJob | None


class BrokerItems(StrictModel):
    items: Annotated[list[BackupItem], Field(max_length=10)]

    @model_validator(mode="after")
    def unique_ids(self) -> Self:
        if len({item.id for item in self.items}) != len(self.items):
            raise ValueError("duplicate backup")
        return self


class BackupList(StrictModel):
    available: bool
    items: list[BackupItem]
    active_job: BackupJob | None


class BackupTicketRequest(StrictModel):
    backup_id: BackupId | None = None
    job_id: UuidString | None = None

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if (self.backup_id is None) == (self.job_id is None):
            raise ValueError("choose one artifact")
        return self


class BackupTicket(StrictModel):
    ticket: str
    filename: str
    size_bytes: Size
    sha256: Digest


@dataclass(frozen=True)
class Artifact:
    path: str
    filename: str
    size: int
    checksum: str


class BrokerUnavailable(RuntimeError):
    pass


def _error(code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=code, detail=detail)


def _broker_client() -> httpx.AsyncClient:
    if _demo_broker_factory is not None:
        return _demo_broker_factory()
    return httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(
            uds="/run/efhc-storage/backup.sock", retries=0,
        ),
        base_url="http://efhc-backup",
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(120.0, connect=3.0),
        headers={"Accept-Encoding": "identity"},
    )


def _check_status(response: httpx.Response) -> None:
    if response.status_code in {200, 201, 202}:
        return
    if response.status_code == 409:
        raise _error(409, "BACKUP_CONFLICT")
    if response.status_code == 404:
        raise _error(404, "BACKUP_NOT_FOUND")
    if response.status_code == 503:
        raise BrokerUnavailable()
    raise _error(502, "BACKUP_BROKER_INVALID")


Model = TypeVar("Model", bound=StrictModel)


async def _broker_json(
    model: type[Model], method: str, path: str,
    body: dict[str, Any] | None = None,
) -> Model:
    try:
        async with _broker_client() as client:
            async with client.stream(
                method, path, json=body,
            ) as response:
                _check_status(response)
                media = response.headers.get("content-type", "")
                if (
                    media.split(";")[0].strip() != "application/json"
                    or response.headers.get(
                        "content-encoding", "identity"
                    ) != "identity"
                ):
                    raise _error(502, "BACKUP_BROKER_INVALID")
                data = bytearray()
                async for block in response.aiter_bytes(8192):
                    data.extend(block)
                    if len(data) > 65536:
                        raise _error(502, "BACKUP_BROKER_INVALID")
                return model.model_validate(json.loads(data))
    except (httpx.ConnectError, httpx.TimeoutException) as exc:
        raise BrokerUnavailable() from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise _error(502, "BACKUP_BROKER_INVALID") from exc


async def _owner(
    ctx: Annotated[Any, Depends(require_admin)],
) -> AdminUser:
    try:
        admin = RBAC.admin_from_auth_context(ctx)
        RBAC.require_role(admin, AdminRole.SUPERADMIN)
        return admin
    except AdminAuthError as exc:
        raise _error(403, "BACKUP_OWNER_REQUIRED") from exc


def _request_id(
    key: Annotated[
        str, Header(alias="Idempotency-Key", pattern=_UUID)
    ],
) -> str:
    return key


Owner = Annotated[AdminUser, Depends(_owner)]
RequestId = Annotated[str, Depends(_request_id)]
Db = Annotated[AsyncSession, Depends(get_db)]


async def _audit(
    db: AsyncSession, admin: AdminUser, action: str,
    kind: str,
) -> None:
    try:
        await AdminLogger.write(
            db, actor_global_id=admin.global_id,
            admin_id=admin.id, action=action,
            entity="backup", meta={"kind": kind}, required=True,
        )
        await db.commit()
    except Exception as exc:
        raise _error(503, "BACKUP_AUDIT_UNAVAILABLE") from exc


@router.get("", response_model=BackupList)
async def admin_backup_list(admin: Owner) -> BackupList:
    try:
        status = await _broker_json(
            BrokerStatus, "GET", "/backup/status",
        )
        items = await _broker_json(BrokerItems, "GET", "/backup/backups")
        return BackupList(
            available=True, items=items.items,
            active_job=status.active_job,
        )
    except BrokerUnavailable:
        return BackupList(available=False, items=[], active_job=None)


@router.post("/jobs", response_model=BackupJob)
async def admin_backup_create(
    body: BackupJobRequest, admin: Owner,
    request_id: RequestId, db: Db,
) -> BackupJob:
    await _audit(db, admin, "backup_job_requested", body.kind)
    try:
        job = await _broker_json(
            BackupJob, "POST", "/backup/jobs",
            {"request_id": request_id, **body.model_dump()},
        )
    except BrokerUnavailable as exc:
        raise _error(503, "BACKUP_UNAVAILABLE") from exc
    if (
        job.id != request_id or job.kind != body.kind
        or (
            body.backup_id is not None
            and job.backup_id != body.backup_id
        )
    ):
        raise _error(502, "BACKUP_BROKER_INVALID")
    return job


async def _read_job(job_id: str) -> BackupJob:
    job = await _broker_json(
        BackupJob, "GET", f"/backup/jobs/{job_id}",
    )
    if job.id != job_id:
        raise _error(502, "BACKUP_BROKER_INVALID")
    return job


@router.get("/jobs/{job_id}", response_model=BackupJob)
async def admin_backup_job(
    job_id: UuidString, admin: Owner,
) -> BackupJob:
    try:
        return await _read_job(job_id)
    except BrokerUnavailable as exc:
        raise _error(503, "BACKUP_UNAVAILABLE") from exc


async def _artifact(body: BackupTicketRequest) -> Artifact:
    if body.backup_id is not None:
        items = await _broker_json(BrokerItems, "GET", "/backup/backups")
        for item in items.items:
            if item.id == body.backup_id:
                return Artifact(
                    f"/backup/backups/{item.id}/full", item.id,
                    item.size_bytes, item.sha256,
                )
        raise _error(404, "BACKUP_NOT_FOUND")
    if body.job_id is None:
        raise _error(422, "BACKUP_SOURCE_INVALID")
    job = await _read_job(body.job_id)
    if (
        job.state != "ready" or job.filename is None
        or job.size_bytes is None or job.sha256 is None
    ):
        raise _error(409, "BACKUP_NOT_READY")
    return Artifact(
        f"/backup/jobs/{job.id}/download", job.filename,
        job.size_bytes, job.sha256,
    )


def _artifact_headers(artifact: Artifact) -> dict[str, str]:
    return {
        **_SAFE_HEADERS,
        "Content-Disposition": (
            f'attachment; filename="{artifact.filename}"'
        ),
        "Content-Length": str(artifact.size),
        "X-Checksum-SHA256": artifact.checksum,
        "Content-Type": "application/octet-stream",
    }


def _download_headers(artifact: Artifact) -> dict[str, str]:
    headers = {
        **_artifact_headers(artifact),
        # This fixed origin applies only to the opaque encrypted artifact,
        # never to authenticated preparation or owner API commands.
        "Access-Control-Allow-Origin": "https://web.telegram.org",
    }
    if _demo_backup_enabled():
        headers["X-EFHC-Backup-Demo"] = "1"
    return headers


def _verify_headers(
    response: httpx.Response, artifact: Artifact,
) -> None:
    _check_status(response)
    if response.status_code != 200:
        raise _error(502, "BACKUP_BROKER_INVALID")
    expected = _artifact_headers(artifact)
    for name in (
        "Content-Disposition", "Content-Length",
        "X-Checksum-SHA256", "Content-Type",
    ):
        if response.headers.get(name) != expected[name]:
            raise _error(502, "BACKUP_ARTIFACT_INVALID")
    if (
        response.headers.get("content-encoding", "identity")
        != "identity"
    ):
        raise _error(502, "BACKUP_ARTIFACT_INVALID")


@dataclass(frozen=True)
class Grant:
    artifact: Artifact
    expires: float


_TICKET_TTL = 120
_REQUEST_TTL = 600


class TicketRegistry:
    """Short-lived, bounded, hashed one-time capabilities."""

    def __init__(self) -> None:
        self.grants: dict[str, Grant] = {}
        self.requests: dict[str, float] = {}
        self.lock = Lock()

    def _purge(self, now: float) -> None:
        self.grants = {
            key: value for key, value in self.grants.items()
            if value.expires > now
        }
        self.requests = {
            key: value for key, value in self.requests.items()
            if value > now
        }

    def reserve(self, request_id: str) -> None:
        with self.lock:
            now = time.monotonic()
            self._purge(now)
            if request_id in self.requests:
                raise _error(409, "BACKUP_TICKET_ALREADY_REQUESTED")
            if len(self.requests) >= 256:
                raise _error(503, "BACKUP_TICKET_CAPACITY")
            self.requests[request_id] = now + _REQUEST_TTL

    def issue(self, artifact: Artifact) -> str:
        with self.lock:
            now = time.monotonic()
            self._purge(now)
            if len(self.grants) >= 64:
                raise _error(503, "BACKUP_TICKET_CAPACITY")
            token = secrets.token_urlsafe(32)
            key = hashlib.sha256(token.encode("ascii")).hexdigest()
            self.grants[key] = Grant(artifact, now + _TICKET_TTL)
            return token

    def _artifact_for(self, token: str, *, consume: bool) -> Artifact:
        key = hashlib.sha256(token.encode("ascii")).hexdigest()
        with self.lock:
            self._purge(time.monotonic())
            grant = (
                self.grants.pop(key, None) if consume
                else self.grants.get(key)
            )
            if grant is None:
                raise _error(404, "BACKUP_TICKET_INVALID")
            return grant.artifact

    def lookup(self, token: str) -> Artifact:
        return self._artifact_for(token, consume=False)

    def redeem(self, token: str) -> Artifact:
        return self._artifact_for(token, consume=True)


_tickets = TicketRegistry()


@router.post("/download-ticket", response_model=BackupTicket)
async def admin_backup_ticket(
    body: BackupTicketRequest, db: Db, admin: Owner,
    request_id: RequestId, response: Response,
) -> BackupTicket:
    _tickets.reserve(request_id)
    await _audit(db, admin, "backup_export_requested", (
        "backup" if body.backup_id else "job"
    ))
    try:
        artifact = await _artifact(body)
        async with _broker_client() as client:
            head = await client.head(artifact.path)
            _verify_headers(head, artifact)
    except (BrokerUnavailable, httpx.HTTPError) as exc:
        raise _error(503, "BACKUP_UNAVAILABLE") from exc
    token = _tickets.issue(artifact)
    for name, value in _SAFE_HEADERS.items():
        response.headers[name] = value
    if _demo_backup_enabled():
        response.headers["X-EFHC-Backup-Demo"] = "1"
    return BackupTicket(
        ticket=token, filename=artifact.filename,
        size_bytes=artifact.size, sha256=artifact.checksum,
    )


async def _close_download(
    upstream: httpx.Response, client: httpx.AsyncClient,
) -> None:
    try:
        await upstream.aclose()
    finally:
        await client.aclose()


async def _verified_stream(
    upstream: httpx.Response, client: httpx.AsyncClient,
    artifact: Artifact,
) -> AsyncIterator[bytes]:
    digest = hashlib.sha256()
    seen = 0
    pending = b""
    try:
        async for block in upstream.aiter_raw(65536):
            seen += len(block)
            if seen > artifact.size:
                raise RuntimeError("BACKUP_ARTIFACT_INVALID")
            digest.update(block)
            if pending:
                yield pending
            pending = block
        if (
            seen != artifact.size
            or digest.hexdigest() != artifact.checksum
        ):
            raise RuntimeError("BACKUP_ARTIFACT_INVALID")
        if pending:
            yield pending
    finally:
        await _close_download(upstream, client)


@router.get(
    "/export-download",
    response_class=StreamingResponse,
    responses={200: {"content": {
        "application/octet-stream": {
            "schema": {"type": "string", "format": "binary"}
        }
    }}},
)
@router.head("/export-download", include_in_schema=False)
async def admin_backup_download(
    request: Request,
    download_token: Annotated[
        str, Query(pattern=r"^[A-Za-z0-9_-]{43}$")
    ],
) -> Response:
    # Native download managers can inspect a grant before starting the
    # transfer. HEAD returns the already verified metadata only; GET
    # remains the sole one-use redemption and rechecks the actual bytes.
    if request.method == "HEAD":
        artifact = _tickets.lookup(download_token)
        return Response(headers=_download_headers(artifact))
    artifact = _tickets.redeem(download_token)
    client = _broker_client()
    upstream: httpx.Response | None = None
    try:
        upstream = await client.send(
            client.build_request("GET", artifact.path), stream=True,
        )
        _verify_headers(upstream, artifact)
    except BaseException as exc:
        if upstream is not None:
            await _close_download(upstream, client)
        else:
            await client.aclose()
        if isinstance(exc, (httpx.HTTPError, BrokerUnavailable)):
            raise _error(503, "BACKUP_UNAVAILABLE") from exc
        raise
    return StreamingResponse(
        _verified_stream(upstream, client, artifact),
        headers=_download_headers(artifact),
        background=BackgroundTask(_close_download, upstream, client),
    )
