#!/usr/bin/env python3
"""Prepare an owner-only staged ENV without logging credential values."""

import argparse
import base64
import os
from pathlib import Path
import re
import secrets
import stat
import sys

KEY = "TON_PROVIDER_SECRETS_ENCRYPTION_KEY"
INDEPENDENT = (KEY, "SECRET_KEY", "ADS_SECRETS_ENCRYPTION_KEY")


def checked_read(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid() or info.st_mode & 0o077
                or info.st_size > 1024 * 1024):
            raise ValueError("Expected owner-only protected ENV")
        return f.read().decode("utf-8")


def configuration(text):
    values = {}
    positions = {}
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        for key in INDEPENDENT:
            pattern = rf"^[ \t]*(?:export[ \t]+)?{key}[ \t]*=(.*)$"
            match = re.match(pattern, line.rstrip("\r\n"))
            if not match:
                continue
            if key in positions:
                raise ValueError("Duplicate protected ENV assignment")
            value = match.group(1).strip()
            if value.startswith(("'", '"')):
                quote = value[0]
                if len(value) < 2 or not value.endswith(quote):
                    raise ValueError("Invalid protected ENV assignment")
                value = value[1:-1]
            positions[key] = index
            values[key] = value
    master = values.get(KEY, "")
    if master:
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}=", master):
            raise ValueError("Invalid independent TON encryption master")
        if base64.urlsafe_b64encode(
            base64.urlsafe_b64decode(master)
        ).decode("ascii") != master:
            raise ValueError("Invalid independent TON encryption master")
        if master in {values.get(key) for key in INDEPENDENT[1:]}:
            raise ValueError("TON encryption master is not independent")
    return lines, positions, master


def prepare(source, destination):
    text = checked_read(source)
    lines, positions, master = configuration(text)
    if not master:
        master = base64.urlsafe_b64encode(
            secrets.token_bytes(32)
        ).decode("ascii")
        assignment = f"{KEY}='{master}'\n"
        if KEY in positions:
            lines[positions[KEY]] = assignment
        else:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += "\n"
            lines.append(assignment)
        text = "".join(lines)
    # Exclusive file in the managed private staging directory.
    fd = os.open(
        destination,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
    )
    with os.fdopen(fd, "wb") as output:
        output.write(text.encode("utf-8"))
        output.flush()
        os.fsync(output.fileno())


def main():
    if len(sys.argv) >= 5 and sys.argv[1] == "--exec-with-master":
        try:
            _, _, master = configuration(checked_read(Path(sys.argv[2])))
            if sys.argv[3] != "--":
                raise ValueError
            env = os.environ.copy()
            env[KEY] = master
            os.execvpe(sys.argv[4], sys.argv[4:], env)
        except (OSError, ValueError, UnicodeError):
            raise SystemExit("EFHC protected TON configuration invalid") from None
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        prepare(args.source, args.destination)
    except (OSError, ValueError, UnicodeError):
        raise SystemExit("EFHC protected TON configuration invalid") from None


if __name__ == "__main__":
    main()
