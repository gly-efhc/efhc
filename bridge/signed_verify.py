"""Explicit pinned SSH control for isolated post-signature inspection."""
import hmac
import ipaddress
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

from bridge.signed_verify_worker import config, HEX64


def verified_result(value, c):
    if value in ({"status": "NOT_STARTED"}, {"status": "RECONCILE_REQUIRED"}):
        return "BRIDGE_SIGNED_VERIFY_STATUS " + value["status"]
    expected = {
        "status": "SIGNED_CANDIDATE_VERIFIED", "claim": c["claim"],
        "signed_sha256": c["signed_sha256"], "signed_size": c["signed_size"],
        "sfx_sha256": c["sfx_sha256"], "sfx_bytes": c["sfx_bytes"],
        "manifest_sha256": c["manifest_sha256"], "inner_zip_sha256": c["inner_zip_sha256"],
        "inner_zip_bytes": c["inner_zip_bytes"], "fingerprint": c["fingerprint"],
        "source_sha": c["source_sha"], "extract": "PASS", "inner_verify": "PASS",
        "inspect": "PASS", "runtime": "NOT_RUN", "publication": "NOT_PUBLISHED",
    }
    if "version" in c:
        expected.update(version=c["version"], series=c["series"])
    if (set(value) != set(expected) | {"signature_sha256", "keyring_sha256"}
            or any(value[k] != v for k, v in expected.items())
            or any(not HEX64.fullmatch(value[k]) for k in ("signature_sha256", "keyring_sha256"))):
        raise ValueError()
    return "BRIDGE_SIGNED_VERIFY_PASS " + json.dumps(value, separators=(",", ":"))


def signed_verify(control, expected, host, host_pin, raw, action):
    try:
        if action not in {"verify", "status"}:
            raise ValueError()
        c = config(raw)
        if (not control.match(control.FINGERPRINT, expected)
                or not control.match(control.FINGERPRINT, host_pin) or "%" in host):
            raise ValueError()
        address = str(ipaddress.ip_address(host))
        worker = Path(__file__).with_name("signed_verify_worker.py").read_text()
        command = "/usr/bin/python3 -I -c " + shlex.quote(worker)
        command += " " + action + " " + shlex.quote(json.dumps(c, separators=(",", ":")))
        with control.verified_bootstrap_identity(expected) as identity:
            candidate = control.scan_host_key(address)
            if candidate is None or not hmac.compare_digest(candidate[0], host_pin):
                raise ValueError()
            with tempfile.NamedTemporaryFile(mode="w+b") as known:
                os.fchmod(known.fileno(), 0o600)
                known.write(address.encode("ascii") + b" " + candidate[1])
                known.flush()
                argv = control.bootstrap_ssh_argv(address, identity, known.name)
                argv[-1] = command
                result = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, timeout=180, check=True,
                                        env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        if len(result.stdout) > 2048:
            raise ValueError()
        return verified_result(json.loads(result.stdout), c)
    except (control.BootstrapKeyError, control.Invalid, OSError, ValueError, TypeError,
            KeyError, AttributeError, subprocess.SubprocessError):
        return "BRIDGE_SIGNED_VERIFY_RECONCILE_REQUIRED"
