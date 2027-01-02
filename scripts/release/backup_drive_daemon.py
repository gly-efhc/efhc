#!/usr/bin/env python3
"""Dedicated local Drive worker. No remote listener; root-only peer check."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import re
import socket
import socketserver
import stat
import struct
import sys
from http.server import BaseHTTPRequestHandler
from threading import Lock, Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.services.admin.backup_drive_worker import (  # noqa: E402
    BackupDriveWorker, DriveError, EncryptedStateStore, OAuthClient, SealedArtifact,
)
from backup_drive_google import GoogleDriveProvider  # noqa: E402
from backup_drive_enqueue import SpoolError, spool_lock  # noqa: E402

_HOME = Path("/var/lib/efhc-drive")
_SOCKET = Path("/run/efhc-drive/worker.sock")
_NAME = re.compile(r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-[a-zA-Z0-9]{1,80}\.tar\.gz\.enc")
_MAX = 16384


def _private(path: Path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077 or info.st_nlink != 1):
        os.close(fd)
        raise DriveError("DRIVE_SPOOL_SOURCE_INVALID")
    return os.fdopen(fd, "rb")


class Service:
    def __init__(self, worker: BackupDriveWorker, inbox: Path):
        self.worker, self.inbox = worker, inbox
        self.lock = Lock()
        self.active = False
        self.wake_requested = False
        self.last_error: str | None = None
        self.snapshot = worker.status(worker.owner)

    def status(self, owner: str) -> dict:
        # Avoid waiting on a large upload or an external provider.
        self.worker._owner(owner)
        with self.lock:
            if not self.active:
                self.snapshot = self.worker.status(owner)
            response = dict(self.snapshot)
            response["upload_in_progress"] = self.active
            response["queued_local_copies"] = sum(1 for path in self.inbox.iterdir() if _NAME.fullmatch(path.name))
            response["worker_error_code"] = self.last_error or ("DRIVE_PREVIOUS_SPOOL_FAILURE" if (_HOME / "spool-error").is_file() else None)
            return response

    def wake(self):
        with self.lock:
            if self.active:
                self.wake_requested = True
                return
            self.active = True
        Thread(target=self._drain, daemon=True).start()

    def _drain(self):
        failed = False
        try:
            while True:
                with self.lock:
                    self.wake_requested = False
                if self.worker.status(self.worker.owner)["state"] not in {"connected", "quota_full"}:
                    break
                for path in sorted(self.inbox.iterdir()):
                    if not _NAME.fullmatch(path.name):
                        continue
                    # Root publish and spool cleanup share a local lock;
                    # do not hold it over any network operation.
                    with spool_lock(self.inbox, os.geteuid()):
                        with _private(self.inbox / (path.name + ".sha256")) as checksum_file:
                            checksum = checksum_file.read(257)
                        stream = _private(path)
                    with stream:
                        match = re.fullmatch(rb"([0-9a-f]{64})  " + re.escape(path.name.encode("ascii")) + rb"\n", checksum)
                        if not match:
                            raise DriveError("DRIVE_SPOOL_SOURCE_INVALID")
                        item = SealedArtifact(path.name, os.fstat(stream.fileno()).st_size, match[1].decode("ascii"))
                        result = self.worker.upload(item, stream)
                    # Only remove this disposable *spool* copy after durable
                    # verified receipts for ciphertext and sidecar. Never touch
                    # canonical local/Google versions or re-create deleted remote copies.
                    with spool_lock(self.inbox, os.geteuid()):
                        path.unlink()
                        (self.inbox / (path.name + ".sha256")).unlink()
                    with self.lock:
                        self.snapshot = result
                        self.last_error = None
                with self.lock:
                    if not self.wake_requested:
                        break
        except (DriveError, SpoolError, OSError) as exc:
            failed = True
            with self.lock:
                self.last_error = str(exc) if isinstance(exc, (DriveError, SpoolError)) else "DRIVE_SPOOL_UNAVAILABLE"
            print("[EFHC] Drive upload pending; see owner status", file=sys.stderr)
        finally:
            try:
                snapshot = self.worker.status(self.worker.owner)
            except DriveError:
                snapshot = self.snapshot
                failed = True
            # Transition under the same lock as wake(). A wake arriving after
            # the loop's final false check either schedules another pass
            # here, or sees active=False and starts a pass itself.
            with self.lock:
                self.snapshot = snapshot
                restart = self.wake_requested and not failed
                self.wake_requested = False
                self.active = restart
            if restart:
                Thread(target=self._drain, daemon=True).start()

    def command(self, command: str, body: dict) -> dict:
        owner = body.get("owner")
        if command == "wake" and not body:
            self.wake()
            return {"accepted": True}
        if command == "status" and set(body) == {"owner"} and isinstance(owner, str):
            return self.status(owner)
        with self.lock:
            if self.active:
                raise DriveError("DRIVE_WORKER_BUSY")
            if command == "start" and set(body) == {"owner"} and isinstance(owner, str):
                result = {"authorization_url": self.worker.start(owner)}
            elif command == "callback" and set(body) == {"state", "code"} and all(isinstance(v, str) for v in body.values()):
                self.worker.callback(body["state"], body["code"])
                result = {"accepted": True}
            elif command == "confirm" and set(body) == {"owner", "confirmation_id"} and isinstance(owner, str) and isinstance(body["confirmation_id"], str):
                result = self.worker.confirm(owner, body["confirmation_id"])
            elif command == "disconnect" and set(body) == {"owner"} and isinstance(owner, str):
                result = self.worker.disconnect(owner)
            else:
                raise DriveError("DRIVE_REQUEST_INVALID")
            self.snapshot = self.worker.status(self.worker.owner)
        if command == "confirm":
            self.wake()
        return result


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(90)
        super().setup()

    def log_message(self, *_):
        return None

    def _reply(self, status, result):
        raw = json.dumps(result, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self):
        try:
            lengths = self.headers.get_all("Content-Length") or []
            if (self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json"
                    or len(lengths) != 1 or not lengths[0].isdigit() or not 0 < int(lengths[0]) <= _MAX):
                raise DriveError("DRIVE_REQUEST_INVALID")
            def unique(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError
                    result[key] = value
                return result
            body = json.loads(self.rfile.read(int(lengths[0])), object_pairs_hook=unique)
            if not isinstance(body, dict):
                raise DriveError("DRIVE_REQUEST_INVALID")
            result = self.server.service.command(self.path.removeprefix("/"), body)
            self._reply(200, result)
        except DriveError as exc:
            code = str(exc)
            self._reply(409, {"error_code": code})
        except (OSError, ValueError):
            self._reply(503, {"error_code": "DRIVE_WORKER_UNAVAILABLE"})


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, address, service):
        self.service = service
        super().__init__(address, Handler)

    def verify_request(self, request, _address):
        try:
            _pid, uid, _gid = struct.unpack("3i", request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            return uid == 0
        except (OSError, struct.error):
            return False

    def handle_error(self, *_):
        return None


def config_store():
    return EncryptedStateStore(_HOME / "config", _HOME / "worker.key")


def configure():
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise DriveError("DRIVE_LOCAL_INTERACTIVE_SETUP_REQUIRED")
    store = config_store()
    if store.load():
        raise DriveError("DRIVE_CONFIG_ALREADY_EXISTS")
    owner = input("EFHC OWNER Global ID: ").strip()
    client_id = input("Google OAuth web client ID: ").strip()
    client_secret = getpass.getpass("Google OAuth client secret (hidden): ").strip()
    callback = input("Registered HTTPS callback: ").strip()
    if not owner.isascii() or not owner:
        raise DriveError("DRIVE_OWNER_REQUIRED")
    OAuthClient(client_id, client_secret, callback)
    store.save({"owner": owner, "client_id": client_id, "client_secret": client_secret, "redirect_uri": callback})
    print("Encrypted Drive client configuration stored.")


def main():
    os.umask(0o077)
    if os.geteuid() == 0:
        raise DriveError("DRIVE_DEDICATED_UID_REQUIRED")
    parser = argparse.ArgumentParser()
    parser.add_argument("--configure", action="store_true")
    args = parser.parse_args()
    if args.configure:
        configure()
        return
    config = config_store().load()
    if set(config) != {"owner", "client_id", "client_secret", "redirect_uri"}:
        raise DriveError("DRIVE_CLIENT_NOT_CONFIGURED")
    worker = BackupDriveWorker(OAuthClient(config["client_id"], config["client_secret"], config["redirect_uri"]),
                               EncryptedStateStore(_HOME / "state", _HOME / "worker.key"),
                               GoogleDriveProvider(), config["owner"])
    service = Service(worker, _HOME / "inbox")
    if _SOCKET.exists() or _SOCKET.is_symlink():
        # RuntimeDirectory belongs to the service; do not replace a live socket.
        raise DriveError("DRIVE_SOCKET_ALREADY_EXISTS")
    with Server(str(_SOCKET), service) as server:
        _SOCKET.chmod(0o600)
        service.wake()
        try:
            server.serve_forever()
        finally:
            _SOCKET.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        main()
    except DriveError as error:
        print("[EFHC] " + str(error), file=sys.stderr)
        raise SystemExit(1) from None
