"""Classify a proven CSS-only change for TEST visual preview; fail closed otherwise."""
import argparse
import re
import subprocess
from pathlib import PurePosixPath


def git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)


def css_path(path):
    p = PurePosixPath(path)
    return (
        p.suffix == ".css"
        and (
            p.parent == PurePosixPath("frontend/src/styles")
            or (
                p.parent == PurePosixPath("frontend/public")
                and p.name in {
                    "react-runtime-layout.css",
                    "header-theme-material.css",
                    "exchange-withdraw-material.css",
                    "progress-models.css",
                    "frame-thickness-contract.css",
                }
            )
        )
    )


def visual_test_path(path):
    p = PurePosixPath(path)
    return (
        p.suffix == ".mjs"
        and p.parent in {
            PurePosixPath("tests/frontend/parity"),
            PurePosixPath("tests/frontend/regression"),
        }
    )


def classify(base, head):
    if not all(re.fullmatch(r"[0-9a-f]{40}", s or "") for s in (base, head)):
        return False
    try:
        if git("rev-parse", "HEAD").decode().strip() != head:
            return False
        git("merge-base", "--is-ancestor", base, head)
        raw = git("diff", "--name-status", "-z", "--no-renames", base, head, "--")
        parts = raw.split(b"\0")
        if not parts or parts[-1] != b"":
            return False
        parts = parts[:-1]
        if not parts or len(parts) % 2:
            return False
        styles = 0
        for status, encoded in zip(parts[::2], parts[1::2]):
            path = encoded.decode("utf-8")
            if status != b"M" or not (css_path(path) or visual_test_path(path)):
                return False
            for rev in (base, head):
                entry = git("ls-tree", "-z", rev, "--", path)
                if not entry.startswith(b"100644 blob "):
                    return False
            styles += int(css_path(path))
        return styles > 0
    except (subprocess.CalledProcessError, UnicodeError, OSError):
        return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="")
    parser.add_argument("--head", required=True)
    args = parser.parse_args()
    print("true" if classify(args.base, args.head) else "false")
