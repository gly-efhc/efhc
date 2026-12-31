"""Pinned SSH transport for harmless OWNER backup delivery tests only."""
from __future__ import annotations

import hmac
import ipaddress
import os
import re
import shlex
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from bridge.backup_delivery import (
    FIXTURE, MAX_AGE_SECONDS, DeliveryUnavailable, FixtureConfig,
)

OWNER_SECRET = Path("/etc/secrets/efhc-backup-owner-password")
OWNER_NATIVE_SECRET = Path("/opt/render/project/src/efhc-backup-owner-password")
# The remote path, content, and operation are fixed; no HTTP input enters SSH.
# A retry cannot delete the durable marker or regenerate anything.
_REMOTE_FIXTURE = r"""
import os
import stat
import sys
import time

expiry = int(sys.argv[1])
if os.geteuid() != 0 or not 0 < expiry - time.time() <= 900:
    raise SystemExit(1)
parent = os.open("/var/lib", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
directory = marker = None
try:
    try:
        os.mkdir("efhc-backup-delivery-fixture", 0o700, dir_fd=parent)
        os.fsync(parent)
    except FileExistsError:
        pass
    directory = os.open("efhc-backup-delivery-fixture",
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                        dir_fd=parent)
    info = os.fstat(directory)
    if info.st_uid != 0 or info.st_mode & 0o077:
        raise SystemExit(1)
    if not 0 < expiry - time.time() <= 900:
        raise SystemExit(1)
    marker = os.open("claimed", os.O_WRONLY | os.O_CREAT |
                     os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    os.fsync(marker)
    os.fsync(directory)
    sys.stdout.buffer.write(b"EFHC synthetic encrypted-backup delivery fixture only\n")
    sys.stdout.buffer.flush()
except OSError:
    raise SystemExit(1)
finally:
    if marker is not None:
        os.close(marker)
    if directory is not None:
        os.close(directory)
    os.close(parent)
"""


def read_owner_password() -> bytes:
    # Exactly these two documented Render locations; never scan other files.
    for path in (OWNER_SECRET, OWNER_NATIVE_SECRET):
        try:
            with path.open("rb") as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise DeliveryUnavailable("fixture unavailable")
                raw = source.read(131)
            break
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise DeliveryUnavailable("fixture unavailable") from exc
    else:
        raise DeliveryUnavailable("fixture unavailable")
    if len(raw) > 130:
        raise DeliveryUnavailable("fixture unavailable")
    if raw.endswith(b"\r\n"):
        raw = raw[:-2]
    elif raw.endswith(b"\n"):
        raw = raw[:-1]
    return raw


def read_config() -> FixtureConfig:
    try:
        expiry = os.environ["BRIDGE_BACKUP_FIXTURE_EXPIRES_AT"]
        if not re.fullmatch(r"[0-9]{10}", expiry):
            raise DeliveryUnavailable("fixture unavailable")
        return FixtureConfig(read_owner_password(),
                             os.environ["BRIDGE_BACKUP_OWNER_ORIGIN"],
                             int(expiry))
    except (KeyError, ValueError, TypeError) as exc:
        raise DeliveryUnavailable("fixture unavailable") from exc


class PinnedFixtureClaim:
    """A single authenticated request may claim harmless bytes on the VPS.

    The same existing pinned transport is injected, avoiding a second SSH
    security implementation. No production key generation, GPG, or secret
    transfer is implemented here.
    """
    def __init__(self, expected, host, host_pin, control):
        if (not control.match(control.FINGERPRINT, expected)
                or not control.match(control.FINGERPRINT, host_pin)
                or "%" in host):
            raise DeliveryUnavailable("fixture unavailable")
        try:
            self.address = str(ipaddress.ip_address(host))
        except ValueError as exc:
            raise DeliveryUnavailable("fixture unavailable") from exc
        self.expected = expected
        self.host_pin = host_pin
        self.control = control

    def claim(self, expires_at):
        if (type(expires_at) is not int
                or not 0 < expires_at - time.time() <= MAX_AGE_SECONDS):
            raise DeliveryUnavailable("fixture unavailable")
        command = "/usr/bin/python3 -c " + shlex.quote(_REMOTE_FIXTURE)
        command += " " + str(expires_at)
        c = self.control
        try:
            with c.verified_bootstrap_identity(self.expected) as identity:
                candidate = c.scan_host_key(self.address)
                if candidate is None:
                    raise DeliveryUnavailable("fixture unavailable")
                observed, public = candidate
                if not hmac.compare_digest(observed, self.host_pin):
                    raise DeliveryUnavailable("fixture unavailable")
                with tempfile.NamedTemporaryFile(mode="w+b") as known:
                    os.fchmod(known.fileno(), 0o600)
                    known.write(self.address.encode("ascii") + b" " + public)
                    known.flush()
                    argv = c.bootstrap_ssh_argv(self.address, identity, known.name)
                    argv[-1] = command
                    reply = c.bootstrap_ssh_read(argv)
            if not hmac.compare_digest(reply, FIXTURE):
                raise DeliveryUnavailable("fixture unavailable")
            return FIXTURE
        except (c.BootstrapKeyError, c.BootstrapSSHError, c.Invalid,
                OSError, ValueError, subprocess.SubprocessError) as exc:
            raise DeliveryUnavailable("fixture unavailable") from exc
