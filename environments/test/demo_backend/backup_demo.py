"""Download-only TEST backup adapter; never opens database or host backups.

The isolated TEST entrypoint explicitly installs this fake-data broker. Its
encrypted files exercise the real owner authorization, audit, one-use ticket,
headers and streaming integrity boundary. They are NOT restore packages.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import secrets
import tarfile
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from threading import Lock

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# Public demonstration format/key, deliberately NOT a release recovery secret.
_MAGIC = b"EFHC-DEMO-DOWNLOAD-ONLY\x00"
_PUBLIC_KEY = hashlib.sha256(b"EFHC public synthetic backup download demo").digest()
_BACKUP = re.compile(r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-DEMO[0-9a-f]{8}\.tar\.gz\.enc")
_JOB = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_LIMIT = 128


def _archive(kind: str) -> bytes:
    # No application dump, real account, credential, or production file.
    manifest = {
        "format": "EFHC-DEMO-DOWNLOAD-ONLY",
        "kind": kind,
        "restorable": False,
        "data": "synthetic",
    }
    files = {
        "DEMO-README.txt": (
            b"DEMO ONLY. Synthetic download test. NOT FOR RESTORE.\n"
            b"Public demonstration encryption; not a production GPG backup.\n"
        ),
        "DEMO-manifest.json": json.dumps(manifest, sort_keys=True).encode("ascii"),
        "DEMO-synthetic.sql": (
            b"-- Synthetic illustrative SQL, not a PostgreSQL custom dump.\n"
            b"CREATE TABLE demo_download (id integer PRIMARY KEY);\n"
            b"INSERT INTO demo_download VALUES (1);\n"
        ),
    }
    if kind == "full":
        files["DEMO-app-placeholder.txt"] = b"No application or secrets included.\n"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, value in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(value)
            item.mode = 0o600
            archive.addfile(item, io.BytesIO(value))
    nonce = secrets.token_bytes(12)
    encrypted = AESGCM(_PUBLIC_KEY).encrypt(nonce, buffer.getvalue(), _MAGIC)
    return _MAGIC + nonce + encrypted


class _Bytes(httpx.AsyncByteStream):
    def __init__(self, content: bytes) -> None:
        self._content = content

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._content


class DemoBackupBroker:
    def __init__(self) -> None:
        self.lock = Lock()
        self.generations: dict[str, tuple[dict, bytes]] = {}
        self.jobs: dict[str, tuple[dict, bytes, tuple]] = {}
        from demo_backend.backup_drive_demo import DemoDrive
        self.drive = DemoDrive()
        self._new_full()

    def _new_full(self) -> tuple[dict, bytes]:
        now = datetime.now(timezone.utc)
        name = (
            "efhc-recovery-" + now.strftime("%Y%m%dT%H%M%SZ")
            + "-DEMO" + secrets.token_hex(4) + ".tar.gz.enc"
        )
        content = _archive("full")
        info = {"id": name, "created_at": now.isoformat(),
                "size_bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        self.generations[name] = (info, content)
        while len(self.generations) > 10:
            del self.generations[next(iter(self.generations))]
        return info, content

    @staticmethod
    def _file(request: httpx.Request, filename: str, content: bytes) -> httpx.Response:
        headers = {
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(content)),
            "X-Checksum-SHA256": hashlib.sha256(content).hexdigest(),
            "Content-Type": "application/octet-stream",
            "Accept-Ranges": "none",
            "Content-Encoding": "identity",
        }
        if request.method == "HEAD":
            return httpx.Response(200, headers=headers)
        return httpx.Response(200, headers=headers, stream=_Bytes(content))

    def _submit(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        identifier, kind, source = body["request_id"], body["kind"], body["backup_id"]
        if not isinstance(identifier, str) or not _JOB.fullmatch(identifier):
            return httpx.Response(400, json={"error_code": "DEMO_INVALID_JOB"})
        old = self.jobs.get(identifier)
        if old:
            if old[2] != (kind, source):
                return httpx.Response(409, json={"error_code": "DEMO_CONFLICT"})
            return httpx.Response(202, json=old[0])
        if kind == "full" and source is None:
            info, content = self._new_full()
            from app.services.admin.backup_drive_worker import DriveError
            try:
                self.drive.upload((info, content))
            except DriveError:
                pass  # Synthetic external failure cannot fail local backup.
            backup_id, filename = info["id"], info["id"]
        elif kind == "database" and isinstance(source, str) and source in self.generations:
            backup_id = source
            filename = f"efhc-database-DEMO-{identifier}.tar.gz.enc"
            content = _archive("database")
        else:
            return httpx.Response(404, json={"error_code": "DEMO_NOT_FOUND"})
        job = {
            "id": identifier, "state": "ready", "kind": kind,
            "backup_id": backup_id, "size_bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
            "error_code": None, "filename": filename,
        }
        self.jobs[identifier] = (job, content, (kind, source))
        while len(self.jobs) > _LIMIT:
            del self.jobs[next(iter(self.jobs))]
        return httpx.Response(202, json=job)

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        with self.lock:
            if method == "POST" and path in {
                "/backup/drive/status", "/backup/drive/start",
                "/backup/drive/confirm", "/backup/drive/disconnect",
            }:
                from app.services.admin.backup_drive_worker import DriveError
                try:
                    generation = next(reversed(self.generations.values()))
                    return httpx.Response(200, json=self.drive.command(
                        path.rsplit("/", 1)[1], json.loads(request.content), generation,
                    ))
                except DriveError as exc:
                    return httpx.Response(409, json={"error_code": str(exc)})
            if (method, path) == ("GET", "/backup/status"):
                return httpx.Response(200, json={"available": True, "active_job": None})
            if (method, path) == ("GET", "/backup/backups"):
                return httpx.Response(200, json={
                    "items": [item[0] for item in reversed(self.generations.values())],
                })
            if (method, path) == ("POST", "/backup/jobs"):
                return self._submit(request)
            full = re.fullmatch(r"/backup/backups/([^/]+)/full", path)
            if full and method in {"GET", "HEAD"}:
                identifier = full.group(1)
                item = self.generations.get(identifier)
                if _BACKUP.fullmatch(identifier) and item:
                    return self._file(request, identifier, item[1])
            job_match = re.fullmatch(r"/backup/jobs/([^/]+)(/download)?", path)
            if job_match and _JOB.fullmatch(job_match.group(1)):
                job = self.jobs.get(job_match.group(1))
                if job:
                    if job_match.group(2) and method in {"GET", "HEAD"}:
                        return self._file(request, job[0]["filename"], job[1])
                    if not job_match.group(2) and method == "GET":
                        return httpx.Response(200, json=job[0])
            return httpx.Response(404, json={"error_code": "DEMO_NOT_FOUND"})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.MockTransport(self.handle),
            base_url="http://efhc-backup", trust_env=False,
            follow_redirects=False,
        )


def install_backup_demo() -> None:
    from app.routes.admin_backup_routes import install_demo_backup_broker

    broker = DemoBackupBroker()
    install_demo_backup_broker(broker.client)
