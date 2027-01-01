#!/usr/bin/env python3
"""Read only the canonical encrypted bundle's authenticated payload."""

import argparse
import os
from pathlib import Path
import re
import shutil
import tarfile

from release_package import file_digest


def extract(archive, directory):
    directory.mkdir(mode=0o700)
    with tarfile.open(archive, "r:gz") as source:
        members = {}
        for member in source:
            if not member.isfile() or member.name in members or len(members) == 5:
                raise ValueError("invalid recovery member")
            if member.name not in {"MANIFEST.sha256", "postgres.dump", "release.env"} and not re.fullmatch(
                r"EFHC_Bot_v[0-9]+_[0-9]+(?:_[0-9]+(?:_0[0-9]{3})?)?\.zip(?:\.sha256)?", member.name
            ):
                raise ValueError("unexpected recovery path")
            if member.name == "MANIFEST.sha256" and member.size > 2048:
                raise ValueError("invalid recovery manifest size")
            path = directory / member.name
            with source.extractfile(member) as content, path.open("xb") as output:
                shutil.copyfileobj(content, output)
            members[member.name] = path
    packages = [name for name in members if name.endswith(".zip")]
    if len(packages) != 1:
        raise ValueError("expected exactly one exact release ZIP")
    package = packages[0]
    expected = {"MANIFEST.sha256", "postgres.dump", "release.env", package, package + ".sha256"}
    if set(members) != expected:
        raise ValueError("incomplete recovery bundle")
    manifest = members["MANIFEST.sha256"].read_text()
    calculated = "".join(f"{file_digest(members[name])}  {name}\n"
                         for name in ("postgres.dump", "release.env", package, package + ".sha256"))
    if manifest != calculated:
        raise ValueError("recovery payload checksum mismatch")
    print(members[package])


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    try:
        extract(args.archive, args.destination)
    except (ValueError, OSError, tarfile.TarError) as exc:
        raise SystemExit(f"[EFHC] {exc}") from None
