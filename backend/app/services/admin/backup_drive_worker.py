"""Dormant host-only Google Drive backup coordinator.

No listener or installation side effects. A future restricted daemon supplies an
authenticated OWNER, a private encrypted store, sealed file descriptors, and
the Google REST provider. Never pass a database, release.env, recovery key or
user-supplied filesystem path into this interface.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any, BinaryIO, Protocol
from urllib.parse import urlencode, urlsplit

_SCOPE = "https://www.googleapis.com/auth/drive.file"
_CALLBACK = "/api/backup-drive/oauth-callback"
_BACKUP = re.compile(r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]{1,80}\.tar\.gz\.enc")
_SHA = re.compile(r"[0-9a-f]{64}")
_TTL = 600
_MAX_STATE = 8 * 1024 * 1024
_CHUNK = 4 * 1024 * 1024


class DriveError(RuntimeError):
    """Only fixed public error codes; never expose provider response bodies."""


@dataclass(frozen=True, repr=False)
class OAuthClient:
    client_id: str
    client_secret: str
    redirect_uri: str

    def __post_init__(self) -> None:
        parsed = urlsplit(self.redirect_uri)
        if (not self.client_id or not self.client_secret or parsed.scheme != "https"
                or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment or parsed.path != _CALLBACK):
            raise DriveError("DRIVE_CLIENT_INVALID")


@dataclass(frozen=True)
class SealedArtifact:
    name: str
    size: int
    sha256: str

    def __post_init__(self) -> None:
        if (not _BACKUP.fullmatch(self.name) or not _SHA.fullmatch(self.sha256)
                or type(self.size) is not int or self.size < 1):
            raise DriveError("DRIVE_ARTIFACT_INVALID")

    def verify(self, stream: BinaryIO) -> None:
        stream.seek(0)
        digest = hashlib.sha256()
        remaining = self.size
        while remaining:
            chunk = stream.read(min(remaining, _CHUNK))
            if not chunk:
                raise DriveError("DRIVE_ARTIFACT_INVALID")
            digest.update(chunk)
            remaining -= len(chunk)
        if stream.read(1) or not hmac.compare_digest(digest.hexdigest(), self.sha256):
            raise DriveError("DRIVE_ARTIFACT_INVALID")
        stream.seek(0)


class StateStore(Protocol):
    def load(self) -> dict[str, Any]: ...
    def save(self, state: dict[str, Any]) -> None: ...


class DriveProvider(Protocol):
    def exchange(self, client: OAuthClient, code: str, verifier: str) -> tuple[str, str]: ...
    def refresh(self, client: OAuthClient, refresh: str) -> tuple[str, str]: ...
    def account(self, access: str) -> dict[str, str]: ...
    def new_id(self, access: str) -> str: ...
    def ensure_folder(self, access: str, file_id: str, account: dict[str, str]) -> None: ...
    def ensure_file(self, access: str, file_id: str, folder: str, account: dict[str, str],
                    name: str, stream: BinaryIO, size: int, checksum: str) -> None: ...
    def revoke(self, refresh: str) -> None: ...


class EncryptedStateStore:
    """Dedicated service-owned encrypted state; never part of EFHC recovery.

    Create directory/key explicitly under a least-privilege host service UID.
    GPG receives key file path only; plaintext is via pipes, not filesystem,
    subprocess arguments, stdout logging, or process environment. Backup key
    is forbidden here. One worker process owns this state.
    """

    def __init__(self, directory: Path, key_file: Path):
        directory = Path(directory)
        key_file = Path(key_file)
        # The service installer will pin these paths. Reject release storage,
        # symlinks and paths readable/writeable by other users.
        if (not directory.is_absolute() or not key_file.is_absolute()
                or directory.resolve() != directory or key_file.resolve() != key_file
                or directory == Path("/opt/efhc") or Path("/opt/efhc") in directory.parents
                or key_file == Path("/opt/efhc") or Path("/opt/efhc") in key_file.parents):
            raise DriveError("DRIVE_STATE_PATH_INVALID")
        self._private(directory, directory=True)
        self._private(key_file)
        # GPG reads the first line of a passphrase file. Require exactly
        # 256 bits encoded as 64 lowercase ASCII hex characters and one LF.
        # Raw random bytes could contain LF and silently truncate entropy.
        if key_file.stat().st_size != 65 or not re.fullmatch(rb"[0-9a-f]{64}\n", key_file.read_bytes()):
            raise DriveError("DRIVE_STATE_KEY_INVALID")
        self.directory = directory
        self.key = key_file
        self.path = directory / "oauth-state.gpg"
        self.home = directory / "gnupg"
        self.home.mkdir(mode=0o700, exist_ok=True)
        self._private(self.home, directory=True)

    @staticmethod
    def _private(path: Path, *, directory: bool = False) -> None:
        try:
            info = path.lstat()
        except OSError:
            raise DriveError("DRIVE_STATE_PERMISSION_INVALID") from None
        expected = stat.S_ISDIR if directory else stat.S_ISREG
        if (not expected(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or (not directory and info.st_nlink != 1)):
            raise DriveError("DRIVE_STATE_PERMISSION_INVALID")

    def _gpg(self, operation: list[str], data: bytes) -> bytes:
        args = ["/usr/bin/gpg", "--no-options", "--homedir", str(self.home),
                "--batch", "--quiet", "--pinentry-mode", "loopback",
                "--no-symkey-cache", "--passphrase-file", str(self.key), *operation]
        try:
            result = subprocess.run(args, input=data, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, check=False,
                                    timeout=30, env={"PATH": "/usr/bin:/bin"})
        except (OSError, subprocess.TimeoutExpired):
            raise DriveError("DRIVE_STATE_CRYPTO_FAILED") from None
        if result.returncode or len(result.stdout) > _MAX_STATE + 4096:
            raise DriveError("DRIVE_STATE_CRYPTO_FAILED")
        return result.stdout

    def load(self) -> dict[str, Any]:
        if not self.path.exists() and not self.path.is_symlink():
            return {}
        self._private(self.path)
        if self.path.stat().st_size > _MAX_STATE + 4096:
            raise DriveError("DRIVE_STATE_CAPACITY")
        clear = self._gpg(["--decrypt"], self.path.read_bytes())
        try:
            result = json.loads(clear)
        except (UnicodeError, ValueError):
            raise DriveError("DRIVE_STATE_INVALID") from None
        if not isinstance(result, dict):
            raise DriveError("DRIVE_STATE_INVALID")
        return result

    def save(self, state: dict[str, Any]) -> None:
        clear = json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")
        if len(clear) > _MAX_STATE:
            raise DriveError("DRIVE_STATE_CAPACITY")
        ciphertext = self._gpg(["--cipher-algo", "AES256", "--compress-algo", "none",
                               "--s2k-digest-algo", "SHA256", "--symmetric"], clear)
        fd, name = tempfile.mkstemp(prefix=".oauth-state-", dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(ciphertext)
                output.flush()
                os.fsync(output.fileno())
            os.replace(name, self.path)
            directory_fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(name):
                os.unlink(name)


class BackupDriveWorker:
    """One fixed owner; explicit confirmation; immutable artifact receipts.

    Calls are synchronous for a restricted worker, not a web request thread.
    Failures leave retryable metadata and never delete remote or local backups.
    The caller must schedule attempts after verified local backup completion.
    """

    def __init__(self, client: OAuthClient, store: StateStore, provider: DriveProvider,
                 owner: str, clock: Callable[[], float] = time.time):
        if not owner or not owner.isascii() or len(owner) > 128:
            raise DriveError("DRIVE_OWNER_REQUIRED")
        self.client, self.store, self.provider = client, store, provider
        self.owner, self.clock = owner, clock
        self.lock = RLock()
        self.state = store.load()
        if self.state and self.state.get("owner") != owner:
            raise DriveError("DRIVE_OWNER_REQUIRED")
        if not self.state:
            self.state = {"owner": owner, "phase": "disconnected", "receipts": {}, "jobs": {}}

    def _save(self) -> None:
        self.store.save(self.state)

    def _owner(self, owner: str) -> None:
        if not owner.isascii() or not hmac.compare_digest(self.owner, owner):
            raise DriveError("DRIVE_OWNER_REQUIRED")

    def _expire(self) -> None:
        pending = self.state.get("pending")
        if pending and self.state["phase"] in {"authorizing", "awaiting_confirmation"} and self.clock() >= pending["expires"]:
            if pending.get("refresh"):
                self.state["phase"] = "revocation_required"
            else:
                self.state.pop("pending", None)
                self.state["phase"] = "disconnected"
            self._save()

    def status(self, owner: str) -> dict[str, Any]:
        with self.lock:
            self._owner(owner)
            self._expire()
            identity = self.state.get("account")
            pending = self.state.get("pending")
            if pending and self.state["phase"] == "awaiting_confirmation":
                identity = pending["account"]
            return {"state": self.state["phase"],
                    "account": identity["email"] if identity and self.state["phase"] != "disconnected" else None,
                    "saved_copies": len(self.state["receipts"]),
                    "pending_copies": len(self.state["jobs"]),
                    "state_capacity_bytes": _MAX_STATE,
                    "state_used_bytes": len(json.dumps(self.state, sort_keys=True, separators=(",", ":")).encode("utf-8")),
                    "confirmation_id": pending.get("confirmation_id") if pending and self.state["phase"] == "awaiting_confirmation" else None,
                    "last_upload_at": self.state.get("last_upload_at"),
                    "last_sha256": self.state.get("last_sha256"),
                    "quota_limit_bytes": self.state.get("quota_limit_bytes"),
                    "quota_used_bytes": self.state.get("quota_used_bytes"),
                    "quota_checked_at": self.state.get("quota_checked_at"),
                    "error_code": self.state.get("error_code")}

    def start(self, owner: str) -> str:
        with self.lock:
            self._owner(owner)
            self._expire()
            if self.state["phase"] not in {"disconnected", "reauthorize"}:
                raise DriveError("DRIVE_AUTH_ALREADY_ACTIVE")
            nonce = secrets.token_urlsafe(32)
            verifier = secrets.token_urlsafe(64)
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
            self.state["pending"] = {"hash": hashlib.sha256(nonce.encode("ascii")).hexdigest(),
                                     "verifier": verifier, "expires": self.clock() + _TTL}
            self.state["phase"] = "authorizing"
            self._save()
            return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
                "client_id": self.client.client_id, "redirect_uri": self.client.redirect_uri,
                "response_type": "code", "scope": _SCOPE, "access_type": "offline",
                "prompt": "consent select_account", "state": nonce,
                "code_challenge": challenge, "code_challenge_method": "S256",
            })

    def callback(self, state: str, code: str) -> None:
        """Public OAuth callback only; never establishes EFHC authentication."""
        with self.lock:
            self._expire()
            pending = self.state.get("pending")
            if (not pending or self.state["phase"] != "authorizing"
                    or not isinstance(state, str) or len(state) > 128
                    or not isinstance(code, str) or not 1 <= len(code) <= 8192
                    or not hmac.compare_digest(pending["hash"], hashlib.sha256(state.encode("utf-8")).hexdigest())):
                raise DriveError("DRIVE_STATE_REJECTED")
            verifier = pending["verifier"]
            expires = pending["expires"]
            # Persist consumption before network exchange, including process failure.
            self.state.pop("pending")
            self.state["phase"] = "disconnected"
            self._save()
            access, refresh = self.provider.exchange(self.client, code, verifier)
            if not refresh:
                raise DriveError("DRIVE_ACCOUNT_UNPROVEN")
            # Keep the issued refresh grant encrypted even if identity lookup
            # fails; disable activity and require explicit revocation.
            self.state["pending"] = {"expires": expires, "refresh": refresh}
            self.state["phase"] = "revocation_required"
            self._save()
            account = self.provider.account(access)
            if not account.get("email") or not account.get("permission_id"):
                raise DriveError("DRIVE_ACCOUNT_UNPROVEN")
            self.state["pending"]["account"] = account
            self.state["pending"]["confirmation_id"] = secrets.token_urlsafe(32)
            self.state["phase"] = "awaiting_confirmation"
            self._save()

    def confirm(self, owner: str, confirmation_id: str) -> dict[str, Any]:
        with self.lock:
            self._owner(owner)
            self._expire()
            pending = self.state.get("pending")
            if (not pending or self.state["phase"] != "awaiting_confirmation"
                    or not isinstance(confirmation_id, str) or not confirmation_id.isascii()
                    or not hmac.compare_digest(pending["confirmation_id"], confirmation_id)):
                raise DriveError("DRIVE_CONFIRMATION_REJECTED")
            access, refresh = self.provider.refresh(self.client, pending["refresh"])
            if refresh != pending["refresh"]:
                pending["refresh"] = refresh
                self._save()
            account = self.provider.account(access)
            if (account.get("permission_id") != pending["account"].get("permission_id")
                    or account.get("email") != pending["account"].get("email")):
                raise DriveError("DRIVE_ACCOUNT_UNPROVEN")
            prior = self.state.get("account")
            # Changing storage account must be a separately authorized migration;
            # do not silently orphan prior immutable Drive copies.
            if prior and prior["permission_id"] != account["permission_id"]:
                raise DriveError("DRIVE_ACCOUNT_CHANGE_REQUIRES_APPROVAL")
            folder = self.state.get("folder")
            if folder is None:
                folder = self.provider.new_id(access)
                self.state["folder"] = folder
                self.state["account"] = account
                self._save()
            self.provider.ensure_folder(access, folder, account)
            self.state["account"] = account
            self.state["quota_limit_bytes"] = account.get("quota_limit_bytes")
            self.state["quota_used_bytes"] = account.get("quota_used_bytes")
            self.state["quota_checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
            self.state["refresh"] = refresh
            self.state.pop("pending")
            self.state.pop("error_code", None)
            self.state["phase"] = "connected"
            self._save()
            return self.status(owner)

    def upload(self, item: SealedArtifact, stream: BinaryIO) -> dict[str, Any]:
        with self.lock:
            if self.state["phase"] not in {"connected", "quota_full"}:
                raise DriveError("DRIVE_NOT_CONNECTED")
            item.verify(stream)
            try:
                access, refresh = self.provider.refresh(self.client, self.state["refresh"])
                if refresh != self.state["refresh"]:
                    self.state["refresh"] = refresh
                    self._save()
                account = self.provider.account(access)
                if account["permission_id"] != self.state["account"]["permission_id"]:
                    raise DriveError("DRIVE_ACCOUNT_UNPROVEN")
                self.state["quota_limit_bytes"] = account.get("quota_limit_bytes")
                self.state["quota_used_bytes"] = account.get("quota_used_bytes")
                self.state["quota_checked_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
                folder = self.state["folder"]
                self.provider.ensure_folder(access, folder, account)
                key = item.name
                if key in self.state["receipts"]:
                    old = self.state["receipts"][key]
                    if old["sha256"] != item.sha256 or old["size"] != item.size:
                        raise DriveError("DRIVE_ARTIFACT_CONFLICT")
                    # Historical receipt only. Never recreate a manually deleted copy.
                    return self.status(self.owner)
                job = self.state["jobs"].get(key)
                if job is None:
                    job = {"sha256": item.sha256, "size": item.size,
                           "data_id": self.provider.new_id(access),
                           "checksum_id": self.provider.new_id(access)}
                    self.state["jobs"][key] = job
                    self._save()
                if job["sha256"] != item.sha256 or job["size"] != item.size:
                    raise DriveError("DRIVE_ARTIFACT_CONFLICT")
                checksum = (item.sha256 + "  " + item.name + "\n").encode("ascii")
                self.provider.ensure_file(access, job["data_id"], folder, account,
                                          item.name, stream, item.size, item.sha256)
                self.provider.ensure_file(access, job["checksum_id"], folder, account,
                                          item.name + ".sha256", io.BytesIO(checksum),
                                          len(checksum), hashlib.sha256(checksum).hexdigest())
                self.state["receipts"][key] = job
                self.state["jobs"].pop(key)
                self.state["last_sha256"] = item.sha256
                self.state["last_upload_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock()))
                self.state["phase"] = "connected"
                self.state.pop("error_code", None)
                self._save()
                return self.status(self.owner)
            except DriveError as exc:
                code = str(exc)
                self.state["error_code"] = code
                if code == "DRIVE_REAUTHORIZE_REQUIRED":
                    self.state["phase"] = "reauthorize"
                elif code == "DRIVE_QUOTA_FULL":
                    self.state["phase"] = "quota_full"
                self._save()
                raise

    def disconnect(self, owner: str) -> dict[str, Any]:
        with self.lock:
            self._owner(owner)
            pending_refresh = self.state.get("pending", {}).get("refresh")
            active_refresh = self.state.get("refresh")
            self.state["phase"] = "revocation_required" if pending_refresh or active_refresh else "disconnected"
            self._save()  # Disable uploads before attempting revocation.
            if pending_refresh:
                self.provider.revoke(pending_refresh)
                self.state.pop("pending", None)
                if pending_refresh == active_refresh:
                    self.state.pop("refresh", None)
                    active_refresh = None
                self._save()
            if active_refresh:
                self.provider.revoke(active_refresh)
                self.state.pop("refresh", None)
                self._save()
            self.state["phase"] = "disconnected"
            self.state.pop("pending", None)
            self.state.pop("error_code", None)
            self._save()
            return self.status(owner)
