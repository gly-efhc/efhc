#!/usr/bin/env python3
"""Independent verifier: obtain this tool and trusted keyring out of band.

Never execute an unverified .run to verify itself. Verify a private snapshot
and execute that same snapshot only on an explicit authenticated apply.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

MAX_SFX = 600 * 1024 * 1024
FINGERPRINT = re.compile(r"[0-9A-F]{40}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,150}\.run")


def snapshot(source, destination, limit):
    with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as inp:
        info = os.fstat(inp.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("invalid input")
        with destination.open("xb") as out:
            remaining = limit
            while chunk := inp.read(min(1024 * 1024, remaining + 1)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError("input exceeds limit")
                out.write(chunk)


def authenticate(directory, artifact, sidecar, signature, keyring, fingerprint):
    if not NAME.fullmatch(artifact.name) or not FINGERPRINT.fullmatch(fingerprint):
        raise ValueError("invalid artifact or fingerprint")
    candidate = directory / artifact.name
    checksum, detached, trusted = (directory / name for name in ("checksum", "signature", "trusted.gpg"))
    for source, dest, limit in ((artifact, candidate, MAX_SFX), (sidecar, checksum, 512),
                                (signature, detached, 1024 * 1024), (keyring, trusted, 8 * 1024 * 1024)):
        snapshot(source, dest, limit)
    with candidate.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if checksum.read_bytes() != f"{digest}  {artifact.name}\n".encode("ascii"):
        raise ValueError("checksum mismatch")
    home = directory / "gnupg"
    home.mkdir(mode=0o700)
    result = subprocess.run(
        ["gpgv", "--homedir", str(home), "--keyring", str(trusted), "--status-fd", "1",
         str(detached), str(candidate)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False, timeout=60, text=True,
    )
    statuses = [line.split() for line in result.stdout.splitlines() if line.startswith("[GNUPG:] ")]
    valid = [parts for parts in statuses if len(parts) >= 11 and parts[1] == "VALIDSIG"]
    invalid = {"BADSIG", "ERRSIG", "EXPSIG", "EXPKEYSIG", "REVKEYSIG", "NO_PUBKEY", "KEYEXPIRED", "SIGEXPIRED"}
    if (result.returncode or len(valid) != 1 or any(len(p) > 1 and p[1] in invalid for p in statuses)
            or fingerprint not in {valid[0][2], valid[0][11] if len(valid[0]) > 11 else ""}):
        raise ValueError("signature or trusted fingerprint mismatch")
    print("[EFHC] SHA-256 и подпись подтверждены.", flush=True)
    return candidate


def main():
    parser = argparse.ArgumentParser(description="Внешняя проверка подписанного SFX до исполнения")
    parser.add_argument("action", choices=("verify", "inspect", "apply"))
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--checksum", type=Path, required=True)
    parser.add_argument("--signature", type=Path, required=True)
    parser.add_argument("--keyring", type=Path, required=True, help="Независимо полученный бинарный GPG keyring")
    parser.add_argument("--fingerprint", required=True, help="Независимо подтверждённый полный fingerprint")
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    if args.env_file and args.action != "apply":
        parser.error("--env-file разрешён только для apply")
    os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix="efhc-authenticated-") as name:
            candidate = authenticate(Path(name), args.artifact, args.checksum, args.signature,
                                     args.keyring, args.fingerprint.upper())
            if args.action == "verify":
                return
            subprocess.run(["bash", str(candidate), "--check"], check=True)
            command = ["bash", str(candidate), "--", "--inspect" if args.action == "inspect" else "--apply"]
            if args.env_file:
                command += ["--env-file", str(args.env_file.absolute())]
            subprocess.run(command, check=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit("[EFHC] Проверка или выполнение поставки не завершены. Не продолжайте установку без устранения причины.") from None


if __name__ == "__main__":
    main()
