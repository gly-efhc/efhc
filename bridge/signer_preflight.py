"""Signing runtime preflight; no owner key, repository, artifact or remote access."""
import os
from pathlib import Path
import subprocess
import tempfile

from bridge.signing_enrollment_worker import (
    EnrollmentError, fingerprint, gpg, kill_agent,
)


def preflight():
    try:
        for name, args in (
                ("/usr/bin/gpg", ["--version"]),
                ("/usr/bin/gpgconf", ["--version"]),
                ("/usr/bin/openssl", ["version"])):
            subprocess.run([name, *args], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=5, check=True)
        if not os.access("/usr/bin/ssh-keygen", os.X_OK):
            return "BRIDGE_SIGNER_PREFLIGHT_UNAVAILABLE"
        with tempfile.TemporaryDirectory(prefix="efhc-signing-preflight-") as scratch:
            home = Path(scratch) / "gnupg"
            home.mkdir(mode=0o700)
            try:
                password = b"disposable synthetic fixture 2026"
                gpg(home, ["--quick-generate-key", "EFHC disposable signing fixture",
                           "ed25519", "sign", "0"], password)
                identity = fingerprint(home, secret=True)
                data = Path(scratch) / "fixture"
                signature = Path(scratch) / "fixture.sig"
                data.write_bytes(b"EFHC disposable signing runtime check\n")
                gpg(home, ["--local-user", identity, "--detach-sign",
                           "--output", str(signature), str(data)], password)
                status = gpg(home, ["--status-fd", "1", "--verify", str(signature), str(data)])
                marker = b"[GNUPG:] VALIDSIG " + identity.encode("ascii") + b" "
                if not any(row.startswith(marker) for row in status.splitlines()):
                    raise EnrollmentError("disposable signing failed")
            finally:
                kill_agent(home)
        return "BRIDGE_SIGNER_PREFLIGHT_PASS"
    except (OSError, ValueError, EnrollmentError, subprocess.SubprocessError):
        return "BRIDGE_SIGNER_PREFLIGHT_UNAVAILABLE"
