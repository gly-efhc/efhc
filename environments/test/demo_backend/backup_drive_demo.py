"""TEST-only provider double using the real host coordinator, never Google."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import io
from urllib.parse import parse_qs, urlsplit

from app.services.admin.backup_drive_worker import (
    BackupDriveWorker, DriveError, OAuthClient, SealedArtifact,
)


class _MemoryStore:
    def __init__(self):
        self.value = {}

    def load(self):
        return deepcopy(self.value)

    def save(self, state):
        self.value = deepcopy(state)


class _Provider:
    def __init__(self):
        self.counter = 0
        self.files = {}
        self.folder = None

    def exchange(self, client, code, verifier):
        if code != "synthetic-code" or len(verifier) < 43:
            raise DriveError("DRIVE_STATE_REJECTED")
        return "synthetic-access", "synthetic-refresh"

    def refresh(self, client, refresh):
        if refresh != "synthetic-refresh":
            raise DriveError("DRIVE_REAUTHORIZE_REQUIRED")
        return "synthetic-access", refresh

    def account(self, access):
        return {"email": "backup-owner@example.invalid", "permission_id": "synthetic-owner",
                "quota_limit_bytes": "10000000",
                "quota_used_bytes": str(sum(item[1] for item in self.files.values()))}

    def new_id(self, access):
        self.counter += 1
        return f"synthetic-file-{self.counter}"

    def ensure_folder(self, access, file_id, account):
        if self.folder not in {None, file_id}:
            raise DriveError("DRIVE_FOLDER_UNPROVEN")
        self.folder = file_id

    def ensure_file(self, access, file_id, folder, account, name, stream, size, checksum):
        data = stream.read()
        if folder != self.folder or len(data) != size or hashlib.sha256(data).hexdigest() != checksum:
            raise DriveError("DRIVE_ARTIFACT_UNPROVEN")
        existing = self.files.get(file_id)
        record = (name, size, checksum)
        if existing is not None and existing != record:
            raise DriveError("DRIVE_ARTIFACT_CONFLICT")
        if existing is None and len(self.files) >= 256:
            raise DriveError("DRIVE_QUOTA_FULL")
        self.files[file_id] = record

    def revoke(self, refresh):
        return None


class DemoDrive:
    def __init__(self):
        self.worker = None
        self.store = _MemoryStore()
        self.provider = _Provider()

    def _worker(self, owner):
        if self.worker is None:
            self.worker = BackupDriveWorker(
                OAuthClient("synthetic-client", "synthetic-secret",
                            "https://example.invalid/api/backup-drive/oauth-callback"),
                self.store, self.provider, owner,
            )
        self.worker._owner(owner)
        return self.worker

    def command(self, command, body, generation):
        owner = body.get("owner")
        if not isinstance(owner, str):
            raise DriveError("DRIVE_OWNER_REQUIRED")
        worker = self._worker(owner)
        if command == "status" and set(body) == {"owner"}:
            return worker.status(owner)
        if command == "start" and set(body) == {"owner"}:
            url = worker.start(owner)
            state = parse_qs(urlsplit(url).query)["state"][0]
            worker.callback(state, "synthetic-code")
            return {"authorization_url": None}
        if command == "confirm" and set(body) == {"owner", "confirmation_id"}:
            worker.confirm(owner, body["confirmation_id"])
            self.upload(generation)
            return worker.status(owner)
        if command == "disconnect" and set(body) == {"owner"}:
            return worker.disconnect(owner)
        raise DriveError("DRIVE_REQUEST_INVALID")

    def upload(self, generation):
        if self.worker is None or self.worker.status(self.worker.owner)["state"] not in {"connected", "quota_full"}:
            return
        info, ciphertext = generation
        self.worker.upload(SealedArtifact(info["id"], info["size_bytes"], info["sha256"]), io.BytesIO(ciphertext))
