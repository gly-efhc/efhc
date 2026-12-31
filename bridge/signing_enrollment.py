"""Owner-authenticated signing enrollment; fixed pinned SSH transport."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import selectors
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qsl

from bridge.backup_delivery import DeliveryUnavailable, make_fixture_handler
from bridge.signing_enrollment_worker import LIMIT, PASS, FPR

MAX_REPLY = LIMIT + 1024
PAGE = (
    '<!doctype html><html lang="ru"><meta charset="utf-8">'
    '<meta name="viewport" content="width=device-width, initial-scale=1">'
    '<title>EFHC RELEASE: ключ подписи</title>'
    '<h1>Ключ подписи EFHC RELEASE</h1>'
    '<p>Создайте отдельную парольную фразу (20–128 символов). '
    'Сохраните её отдельно от зашифрованной копии.</p>'
    '<form action="/enroll/create" method="post">'
    '<label>Парольная фраза <input type="password" name="passphrase" '
    'autocomplete="new-password" minlength="20" maxlength="128" required></label><br>'
    '<label>Повторите <input type="password" name="repeat" '
    'autocomplete="new-password" minlength="20" maxlength="128" required></label><br>'
    '<button type="submit">Создать и скачать зашифрованную копию</button></form>'
    '<p><a href="/enroll/status">Проверить состояние и контрольную сумму</a></p>'
    '<form action="/enroll/download" method="post">'
    '<button type="submit">Скачать уже созданную копию</button></form></html>'
).encode("utf-8")


def ssh_exchange(argv, payload):
    proc = None
    try:
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, close_fds=True,
                                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        assert proc.stdin is not None and proc.stdout is not None
        deadline = time.monotonic() + 180
        proc.stdin.write(payload)
        proc.stdin.close()
        chunks = bytearray()
        with selectors.DefaultSelector() as select:
            select.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select(remaining):
                    raise DeliveryUnavailable("enrollment outcome requires review")
                chunk = os.read(proc.stdout.fileno(), MAX_REPLY + 1 - len(chunks))
                if not chunk:
                    break
                chunks.extend(chunk)
                if len(chunks) > MAX_REPLY:
                    raise DeliveryUnavailable("enrollment outcome requires review")
        if proc.wait(timeout=max(0.001, deadline - time.monotonic())) != 0:
            raise DeliveryUnavailable("enrollment outcome requires review")
        return bytes(chunks)
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeliveryUnavailable("enrollment outcome requires review") from exc
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc.stdin is not None:
                proc.stdin.close()
            if proc.stdout is not None:
                proc.stdout.close()


def reply(raw, action):
    line, sep, data = raw.partition(b"\n")
    if not sep or len(line) > 1024 or len(raw) > MAX_REPLY:
        raise DeliveryUnavailable("enrollment unavailable")
    try:
        meta = json.loads(line)
        if not isinstance(meta, dict):
            raise ValueError()
        status = meta.get("status")
        if status in {"NOT_STARTED", "RECONCILE_REQUIRED"}:
            if set(meta) != {"status"} or data:
                raise ValueError()
        elif status == "READY":
            if (set(meta) not in ({"status", "fingerprint", "sha256", "size"},
                                         {"status", "fingerprint", "sha256", "size", "format"})
                    or ("format" in meta and meta["format"] != "CMS")
                    or not FPR.fullmatch(meta["fingerprint"])
                    or not re.fullmatch(r"[a-f0-9]{64}", meta["sha256"])
                    or type(meta["size"]) is not int
                    or not 0 < meta["size"] <= LIMIT):
                raise ValueError()
            if data:
                if (action in {"status", "inspect", "create-cms"} or len(data) != meta["size"]
                        or hashlib.sha256(data).hexdigest() != meta["sha256"]):
                    raise ValueError()
            elif action == "download":
                raise ValueError()
        else:
            raise ValueError()
    except (TypeError, ValueError, UnicodeError) as exc:
        raise DeliveryUnavailable("enrollment unavailable") from exc
    return meta, data


class PinnedEnrollment:
    def __init__(self, expected, host, host_pin, control):
        if (not control.match(control.FINGERPRINT, expected)
                or not control.match(control.FINGERPRINT, host_pin) or "%" in host):
            raise DeliveryUnavailable("enrollment unavailable")
        try:
            self.address = str(ipaddress.ip_address(host))
        except ValueError as exc:
            raise DeliveryUnavailable("enrollment unavailable") from exc
        self.expected, self.host_pin, self.control = expected, host_pin, control

    def call(self, action, expires_at, password=b""):
        if (action not in {"create", "status", "download", "inspect", "create-cms"}
                or type(expires_at) is not int or not 0 < expires_at - time.time() <= 900
                or (action == "create" and not PASS.fullmatch(password))
                or (action == "create-cms" and not 0 < len(password) <= 2048)
                or (action not in {"create", "create-cms"} and password)):
            raise DeliveryUnavailable("enrollment unavailable")
        worker = Path(__file__).with_name("signing_enrollment_worker.py").read_text()
        command = "/usr/bin/python3 -c " + shlex.quote(worker)
        command += " " + action + " " + str(expires_at)
        c = self.control
        try:
            with c.verified_bootstrap_identity(self.expected) as identity:
                candidate = c.scan_host_key(self.address)
                if candidate is None or not hmac.compare_digest(candidate[0], self.host_pin):
                    raise DeliveryUnavailable("enrollment unavailable")
                with tempfile.NamedTemporaryFile(mode="w+b") as known:
                    os.fchmod(known.fileno(), 0o600)
                    known.write(self.address.encode("ascii") + b" " + candidate[1])
                    known.flush()
                    argv = c.bootstrap_ssh_argv(self.address, identity, known.name)
                    argv[-1] = command
                    payload = password if action == "create-cms" else (
                        password + b"\n" if password else b"")
                    raw = ssh_exchange(argv, payload)
            return reply(raw, action)
        except (c.BootstrapKeyError, c.BootstrapSSHError, c.Invalid,
                OSError, ValueError, subprocess.SubprocessError) as exc:
            raise DeliveryUnavailable("enrollment outcome requires review") from exc


def passphrase_fields(raw):
    try:
        if not 0 < len(raw) <= 1024:
            raise ValueError()
        values = parse_qsl(raw.decode("ascii"), strict_parsing=True,
                           encoding="ascii", errors="strict", max_num_fields=2)
        if len(values) != 2 or {name for name, _ in values} != {"passphrase", "repeat"}:
            raise ValueError()
        data = dict(values)
        password = data["passphrase"].encode("ascii")
        if not PASS.fullmatch(password) or not hmac.compare_digest(
                password, data["repeat"].encode("ascii")):
            raise ValueError()
        return password
    except (UnicodeError, ValueError) as exc:
        raise DeliveryUnavailable("invalid passphrase") from exc


def make_enrollment_handler(config, transport):
    Base = make_fixture_handler(config, None)
    class Handler(Base):
        attachment_filename = "EFHC_RELEASE_SIGNING_BACKUP.tar.gz.gpg"

        def secure(self):
            if not self.auth():
                return False
            if time.time() >= config.expires_at:
                self.send_bytes(410, b"UNAVAILABLE")
                return False
            return True

        def do_GET(self):
            if self.path == "/health":
                self.send_bytes(200, b'{"status":"ok"}', "application/json")
            elif self.path not in {"/enroll", "/enroll/status"}:
                self.send_bytes(404, b"NOT_FOUND")
            elif self.secure():
                if self.path == "/enroll":
                    self.send_bytes(200, PAGE, "text/html; charset=utf-8")
                else:
                    self.result("status")

        def do_POST(self):
            if self.path not in {"/enroll/create", "/enroll/download"}:
                self.send_bytes(404, b"NOT_FOUND")
                return
            if not self.secure():
                return
            lengths = self.headers.get_all("Content-Length", [])
            if (self.headers.get_all("Origin", []) != [config.origin]
                    or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,4}", lengths[0])
                    or self.headers.get_all("Transfer-Encoding", [])
                    or self.headers.get_all("Content-Type", []) != [
                        "application/x-www-form-urlencoded"]):
                self.send_bytes(403, b"REQUEST_REJECTED")
                return
            length = int(lengths[0])
            action = self.path.rsplit("/", 1)[1]
            if action == "download" and length == 0:
                self.result(action)
            elif action == "create" and 0 < length <= 1024:
                try:
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise DeliveryUnavailable("invalid passphrase")
                    password = passphrase_fields(raw)
                except (DeliveryUnavailable, OSError):
                    self.send_bytes(400, b"INVALID_PASSPHRASE")
                    return
                self.result(action, password)
            else:
                self.send_bytes(400, b"REQUEST_REJECTED")

        def result(self, action, password=b""):
            try:
                meta, data = transport.call(action, config.expires_at, password)
            except DeliveryUnavailable:
                self.send_bytes(503, b"RECONCILE_REQUIRED")
                return
            if action == "status":
                self.send_bytes(200, json.dumps(meta).encode("ascii"), "application/json")
            elif meta["status"] == "READY" and data:
                self.send_bytes(200, data, "application/octet-stream", attachment=True)
            else:
                self.send_bytes(409, json.dumps(meta).encode("ascii"), "application/json")
    return Handler
