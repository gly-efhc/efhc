"""Synthetic-only backup delivery contract; never a production key handler."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
import stat
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit

# The prototype intentionally cannot return any real OpenPGP key material.
FIXTURE = b"EFHC synthetic encrypted-backup delivery fixture only\n"
FIXTURE_SHA256 = hashlib.sha256(FIXTURE).hexdigest()
MAX_AGE_SECONDS = 900
TOKEN = re.compile(rb"[A-Za-z0-9_-]{32,128}")
PAGE = (
    '<!doctype html><html lang="ru"><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<title>EFHC: проверка загрузки</title>'
    '<h1>Проверка защищённой загрузки</h1>'
    '<p>Это тестовый файл, не ключ.</p>'
    '<p>SHA-256: ' + FIXTURE_SHA256 + '</p>'
    '<form action="/backup/download" method="post">'
    '<button type="submit">Скачать тестовый файл</button></form></html>'
).encode("utf-8")


class DeliveryUnavailable(RuntimeError):
    """Fixed public error only; never include input or secret material."""


def authorized(password: bytes, headers: list[str]) -> bool:
    if len(headers) != 1 or not headers[0].startswith("Basic "):
        return False
    try:
        encoded = headers[0][6:].encode("ascii")
        if not 1 <= len(encoded) <= 192:
            return False
        decoded = base64.b64decode(encoded, validate=True)
    except (UnicodeError, binascii.Error):
        return False
    return hmac.compare_digest(b"owner:" + password, decoded)


@dataclass(frozen=True, repr=False)
class FixtureConfig:
    password: bytes
    origin: str
    expires_at: float

    def __post_init__(self):
        try:
            url = urlsplit(self.origin)
            valid_origin = (
                url.scheme == "https" and bool(url.hostname)
                and not url.username and not url.password
                and not url.path and not url.query and not url.fragment
                and self.origin == "https://" + url.netloc
                and url.port in (None, 443)
            )
        except ValueError:
            valid_origin = False
        if not TOKEN.fullmatch(self.password) or not valid_origin:
            raise DeliveryUnavailable("invalid fixture configuration")
        if not 0 < self.expires_at - time.time() <= MAX_AGE_SECONDS:
            raise DeliveryUnavailable("invalid fixture expiry")


class FixtureClaim:
    """Durable claim contract on an injected, owner-only directory.

    Tests use disposable local directories. Production must put the same
    atomic claim on persistent VPS storage, not Render's ephemeral disk.
    """
    def __init__(self, directory: Path):
        self.directory = directory

    def claim(self, expires_at: float) -> bytes:
        root = None
        marker = None
        try:
            root = os.open(
                self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            )
            info = os.fstat(root)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise DeliveryUnavailable("fixture unavailable")
            if not 0 < expires_at - time.time() <= MAX_AGE_SECONDS:
                raise DeliveryUnavailable("fixture unavailable")
            # Durable before any bytes are returned. A failed download stays
            # claimed; intentional reissue of the same bytes requires review.
            marker = os.open(
                "claimed", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600, dir_fd=root,
            )
            os.fsync(marker)
            os.fsync(root)
            return FIXTURE
        except OSError as exc:
            raise DeliveryUnavailable("fixture unavailable") from exc
        finally:
            if marker is not None:
                os.close(marker)
            if root is not None:
                os.close(root)


def make_fixture_handler(config: FixtureConfig, claim: FixtureClaim):
    """Standalone handler, not wired into the production Bridge modes."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "EFHC-Backup-Fixture"
        sys_version = ""
        attachment_filename = "efhc-backup-fixture.txt"

        def setup(self):
            self.request.settimeout(10)
            super().setup()

        def log_message(self, _format, *_args):
            return

        def send_bytes(self, status, body, kind="text/plain; charset=utf-8",
                       *, challenge=False, attachment=False):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store, private, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; form-action 'self'; "
                             "frame-ancestors 'none'; base-uri 'none'")
            self.send_header("Connection", "close")
            if challenge:
                self.send_header("WWW-Authenticate",
                                 'Basic realm="EFHC backup fixture"')
            if attachment:
                self.send_header("Content-Disposition",
                                 'attachment; filename="' + self.attachment_filename + '"')
            self.end_headers()
            self.close_connection = True
            if self.command != "HEAD":
                try:
                    self.wfile.write(body)
                except OSError:
                    # The claim has already become durable. No automatic replay.
                    return

        def send_error(self, code, message=None, explain=None):
            self.send_bytes(code, b"REQUEST_REJECTED")

        def auth(self):
            if authorized(config.password, self.headers.get_all("Authorization", [])):
                return True
            self.send_bytes(401, b"UNAUTHORIZED", challenge=True)
            return False

        def do_GET(self):
            if self.path == "/health":
                self.send_bytes(200, b'{"status":"ok"}', "application/json")
            elif self.path != "/backup":
                self.send_bytes(404, b"NOT_FOUND")
            elif self.auth():
                if time.time() >= config.expires_at:
                    self.send_bytes(410, b"UNAVAILABLE")
                else:
                    self.send_bytes(200, PAGE, "text/html; charset=utf-8")

        def do_POST(self):
            if self.path != "/backup/download":
                self.send_bytes(404, b"NOT_FOUND")
                return
            if not self.auth():
                return
            if (self.headers.get_all("Origin", []) != [config.origin]
                    or self.headers.get_all("Content-Length", []) != ["0"]
                    or self.headers.get_all("Transfer-Encoding", [])
                    or self.headers.get_all("Content-Type", []) != [
                        "application/x-www-form-urlencoded"]
                    or time.time() >= config.expires_at):
                self.send_bytes(403, b"REQUEST_REJECTED")
                return
            try:
                data = claim.claim(config.expires_at)
            except DeliveryUnavailable:
                self.send_bytes(410, b"UNAVAILABLE")
                return
            # Even a substituted claim backend cannot leak other bytes.
            if not hmac.compare_digest(data, FIXTURE):
                self.send_bytes(503, b"UNAVAILABLE")
                return
            self.send_bytes(200, data, "application/octet-stream",
                            attachment=True)

    return Handler
