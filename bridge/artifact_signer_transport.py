"""Fixed root-private artifact signing transport, not a remote signing agent."""
import hashlib
import hmac
import json
import os
import re
import stat
import sys
import time
from pathlib import Path

ROOT = Path("/var/lib/efhc-build-artifacts")
BACKUP = Path("/var/lib/efhc-signing-enrollment/backup.tar.gz.cms")
LIMIT = 128 * 1024 * 1024


def protected(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError()


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def checked_file(path, size, digest, expires):
    protected(path)
    source = os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb")
    try:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_size != size
                or info.st_uid != os.geteuid() or info.st_mode & 0o077):
            raise ValueError()
        actual = hashlib.sha256()
        while chunk := source.read(65536):
            if time.time() >= expires:
                raise ValueError()
            actual.update(chunk)
        if not hmac.compare_digest(actual.hexdigest(), digest):
            raise ValueError()
        source.seek(0)
        return source
    except BaseException:
        source.close()
        raise


def operate(action, claim, expires, size, digest, stdin, stdout):
    if (action not in {"claim", "read-artifact", "read-backup", "store-signed", "status"}
            or not re.fullmatch(r"[0-9a-f]{64}", claim)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not 0 < size <= LIMIT or not 0 < expires - time.time() <= 1800):
        raise ValueError()
    protected(ROOT, directory=True)
    folder = ROOT / claim
    protected(folder, directory=True)
    signing = folder / "signing"
    artifact = folder / "ciphertext.cms"
    if action == "status":
        with checked_file(artifact, size, digest, expires):
            pass
        if not signing.exists():
            stdout.write(b'{"status":"NOT_STARTED"}\n')
            return
        protected(signing, directory=True)
        final = signing / "signed.tar.gz"
        if not final.exists():
            stdout.write(b'{"status":"RECONCILE_REQUIRED"}\n')
            return
        protected(final)
        length = final.stat().st_size
        if not 0 < length <= LIMIT:
            raise ValueError()
        with final.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        stdout.write((json.dumps({"status": "STORED", "sha256": checksum, "size": length},
                                 separators=(",", ":")) + "\n").encode("ascii"))
        return
    if action == "claim":
        with checked_file(artifact, size, digest, expires):
            pass
        signing.mkdir(mode=0o700)
        sync_directory(folder)
        stdout.write(b"CLAIMED\n")
        return
    protected(signing, directory=True)
    if action in {"read-artifact", "read-backup"}:
        if (signing / "signed.tar.gz").exists():
            raise ValueError()
        path = artifact if action == "read-artifact" else BACKUP
        if action == "read-backup":
            protected(BACKUP.parent, directory=True)
            if size > 131072:
                raise ValueError()
        with checked_file(path, size, digest, expires) as source:
            while chunk := source.read(65536):
                if time.time() >= expires:
                    raise ValueError()
                stdout.write(chunk)
        return
    # No second signing result, no replacement, no user-provided path.
    final = signing / "signed.tar.gz"
    temporary = signing / "signed.partial"
    if final.exists():
        raise ValueError()
    actual = hashlib.sha256()
    remaining = size
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as target:
        while remaining:
            if time.time() >= expires:
                raise ValueError()
            chunk = stdin.read(min(65536, remaining))
            if not chunk:
                raise ValueError()
            target.write(chunk)
            actual.update(chunk)
            remaining -= len(chunk)
        if stdin.read(1) or not hmac.compare_digest(actual.hexdigest(), digest):
            raise ValueError()
        target.flush()
        os.fsync(target.fileno())
    # Atomic publication with no replacement even if interrupted.
    os.link(temporary, final, follow_symlinks=False)
    temporary.unlink()
    sync_directory(signing)
    stdout.write(b"STORED\n")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if len(sys.argv) != 6 or os.geteuid() != 0:
            raise ValueError()
        action, claim, expires, size, digest = sys.argv[1:]
        operate(action, claim, int(expires), int(size), digest,
                sys.stdin.buffer, sys.stdout.buffer)
    except (ValueError, OSError):
        raise SystemExit(1) from None
