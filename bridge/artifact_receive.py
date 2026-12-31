"""Receive one authorized, bounded ciphertext artifact; no download or command API."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import re
import shlex
import subprocess
import tempfile
import time
from pathlib import Path

from bridge.backup_delivery import DeliveryUnavailable

LIMIT = 128 * 1024 * 1024
HEXDIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
TOKEN = re.compile(r"[A-Za-z0-9_-]{43,128}", re.ASCII)


class Replay(DeliveryUnavailable):
    pass


def read_config(env=None):
    env = os.environ if env is None else env
    digest = env.get("BRIDGE_ARTIFACT_TOKEN_SHA256", "")
    expiry = env.get("BRIDGE_ARTIFACT_EXPIRES_AT", "")
    if not HEXDIGEST.fullmatch(digest) or not re.fullmatch(r"[0-9]{1,12}", expiry):
        raise ValueError("invalid artifact receiver configuration")
    expires_at = int(expiry)
    if not 0 < expires_at - time.time() <= 7200:
        raise ValueError("invalid artifact receiver configuration")
    return digest, expires_at


class PinnedArtifactStore:
    def __init__(self, expected, host, host_pin, control, claim, expires_at):
        if (not control.match(control.FINGERPRINT, expected)
                or not control.match(control.FINGERPRINT, host_pin) or "%" in host):
            raise ValueError("invalid artifact receiver configuration")
        self.host = str(ipaddress.ip_address(host))
        self.expected, self.host_pin, self.control = expected, host_pin, control
        self.claim, self.expires_at = claim, expires_at

    def put(self, source, length, digest):
        if (not HEXDIGEST.fullmatch(digest) or not 0 < length <= LIMIT
                or not HEXDIGEST.fullmatch(self.claim)
                or not 0 < self.expires_at - time.time() <= 7200):
            raise DeliveryUnavailable("artifact unavailable")
        worker = Path(__file__).with_name("artifact_receive_worker.py").read_text()
        command = "/usr/bin/python3 -I -c " + shlex.quote(worker)
        command += " " + " ".join((self.claim, str(self.expires_at), str(length), digest))
        c = self.control
        try:
            with c.verified_bootstrap_identity(self.expected) as identity:
                candidate = c.scan_host_key(self.host)
                if candidate is None or not hmac.compare_digest(candidate[0], self.host_pin):
                    raise DeliveryUnavailable("artifact unavailable")
                with tempfile.NamedTemporaryFile(mode="w+b") as known:
                    os.fchmod(known.fileno(), 0o600)
                    known.write(self.host.encode("ascii") + b" " + candidate[1])
                    known.flush()
                    argv = c.bootstrap_ssh_argv(self.host, identity, known.name)
                    argv[-1] = command
                    result = subprocess.run(
                        argv, stdin=source, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        timeout=min(180, max(1, self.expires_at - time.time())),
                        check=False, close_fds=True,
                        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
            if result.returncode == 0 and result.stdout == b"REPLAY\n":
                raise Replay("artifact claim already consumed")
            if result.returncode != 0 or result.stdout != b"RECEIVED\n":
                raise DeliveryUnavailable("artifact outcome requires review")
        except (c.BootstrapKeyError, c.BootstrapSSHError, c.Invalid, OSError,
                ValueError, subprocess.SubprocessError) as exc:
            raise DeliveryUnavailable("artifact outcome requires review") from exc


def make_artifact_handler(base, token_digest, expires_at, store):
    class Handler(base):
        def do_POST(self):
            if self.path != "/artifact-receive":
                self.send_json(404, {"error": "NOT_FOUND"})
                return
            if time.time() >= expires_at:
                self.send_json(410, {"error": "UNAVAILABLE"})
                return
            auth = self.headers.get_all("Authorization", [])
            token = auth[0][7:] if len(auth) == 1 and auth[0].startswith("Bearer ") else ""
            if (not TOKEN.fullmatch(token) or not hmac.compare_digest(
                    hashlib.sha256(token.encode("ascii")).hexdigest(), token_digest)):
                self.send_json(403, {"error": "REQUEST_REJECTED"})
                return
            lengths = self.headers.get_all("Content-Length", [])
            hashes = self.headers.get_all("X-EFHC-Artifact-SHA256", [])
            if (len(lengths) != 1 or not re.fullmatch(r"[1-9][0-9]{0,8}", lengths[0])
                    or len(hashes) != 1 or not HEXDIGEST.fullmatch(hashes[0])
                    or self.headers.get_all("Transfer-Encoding", [])
                    or self.headers.get_all("Content-Encoding", [])
                    or self.headers.get_all("Expect", [])
                    or self.headers.get_all("Content-Type", []) != ["application/octet-stream"]):
                self.send_json(400, {"error": "REQUEST_REJECTED"})
                return
            length = int(lengths[0])
            if length > LIMIT:
                self.send_json(413, {"error": "REQUEST_REJECTED"})
                return
            try:
                # Disk-backed, bounded ciphertext only; never buffer the whole request.
                with tempfile.TemporaryFile(mode="w+b") as source:
                    digest = hashlib.sha256()
                    remaining = length
                    deadline = min(expires_at, time.time() + 180)
                    while remaining:
                        if time.time() >= deadline:
                            raise ValueError()
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            raise ValueError()
                        source.write(chunk)
                        digest.update(chunk)
                        remaining -= len(chunk)
                    if not hmac.compare_digest(digest.hexdigest(), hashes[0]):
                        raise ValueError()
                    source.flush()
                    source.seek(0)
                    store.put(source, length, hashes[0])
            except Replay:
                self.send_json(409, {"error": "ALREADY_CONSUMED"})
                return
            except DeliveryUnavailable:
                self.send_json(503, {"error": "RECONCILE_REQUIRED"})
                return
            except (ValueError, OSError):
                self.send_json(400, {"error": "REQUEST_REJECTED"})
                return
            self.send_json(201, {"status": "RECEIVED", "sha256": hashes[0], "size": length})
    return Handler
