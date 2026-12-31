"""Root-only fixed artifact receiver; no reads or generic command interface."""
import hashlib
import hmac
import os
import re
import stat
import sys
import time
from pathlib import Path

LIMIT = 128 * 1024 * 1024
ROOT = Path("/var/lib/efhc-build-artifacts")


def receive(root, claim, expiry, length, digest, source, now=time.time):
    if (not re.fullmatch(r"[0-9a-f]{64}", claim)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not 0 < length <= LIMIT or not 0 < expiry - now() <= 7200):
        raise ValueError()
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError()
    folder = root / claim
    try:
        folder.mkdir(mode=0o700)
    except FileExistsError:
        return "REPLAY"
    # The durable exclusive claim is intentionally never released automatically.
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    remaining = length
    actual = hashlib.sha256()
    temporary = folder / "ciphertext.partial"
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as target:
        while remaining:
            if now() >= expiry:
                raise ValueError()
            chunk = source.read(min(65536, remaining))
            if not chunk:
                raise ValueError()
            target.write(chunk)
            actual.update(chunk)
            remaining -= len(chunk)
        if source.read(1) or not hmac.compare_digest(actual.hexdigest(), digest):
            raise ValueError()
        target.flush()
        os.fsync(target.fileno())
    temporary.rename(folder / "ciphertext.cms")
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    return "RECEIVED"


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if len(sys.argv) != 5 or os.geteuid() != 0:
            raise ValueError()
        claim, expiry, length, digest = sys.argv[1:]
        print(receive(ROOT, claim, int(expiry), int(length), digest, sys.stdin.buffer))
    except (ValueError, OSError):
        raise SystemExit(1) from None
