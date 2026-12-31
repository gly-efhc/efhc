"""Authorized fixed signed artifact retrieval and one exact Library upload."""
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import selectors
import shlex
import subprocess
import tempfile
import time

from bridge.backup_delivery import DeliveryUnavailable
from bridge.library_transfer import put_stream
from bridge.signed_verify_worker import config


def signed_artifact_transfer(control, expected, host, host_pin, raw):
    try:
        c = config(raw)
        if (not control.match(control.FINGERPRINT, expected)
                or not control.match(control.FINGERPRINT, host_pin) or "%" in host):
            raise ValueError()
        address = str(ipaddress.ip_address(host))
        worker = Path(__file__).with_name("signed_verify_worker.py").read_text()
        command = "/usr/bin/python3 -I -c " + shlex.quote(worker) + " read-signed "
        command += shlex.quote(json.dumps(c, separators=(",", ":")))
        with tempfile.TemporaryFile(mode="w+b") as artifact:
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
                    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, close_fds=True,
                                            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
                    try:
                        remaining = c["signed_size"]
                        digest = hashlib.sha256()
                        deadline = min(time.monotonic() + 180,
                                       time.monotonic() + c["expires_at"] - time.time())
                        with selectors.DefaultSelector() as selector:
                            selector.register(proc.stdout, selectors.EVENT_READ)
                            while True:
                                wait = deadline - time.monotonic()
                                if wait <= 0 or not selector.select(wait):
                                    raise ValueError()
                                data = os.read(proc.stdout.fileno(), min(65536, remaining + 1))
                                if not data:
                                    break
                                if len(data) > remaining:
                                    raise ValueError()
                                artifact.write(data)
                                digest.update(data)
                                remaining -= len(data)
                        if (remaining or digest.hexdigest() != c["signed_sha256"]
                                or proc.wait(timeout=max(0.001, deadline - time.monotonic())) != 0):
                            raise ValueError()
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()
                        proc.stdout.close()
            artifact.flush()
            artifact.seek(0)
            headers = json.loads(os.environ["BRIDGE_LIBRARY_UPLOAD_HEADERS"])
            if not isinstance(headers, dict) or time.time() >= c["expires_at"]:
                raise ValueError()
            put_stream(artifact, c["signed_size"], "application/octet-stream",
                       os.environ["BRIDGE_LIBRARY_UPLOAD_URL"], headers)
        return "BRIDGE_SIGNED_ARTIFACT_TRANSFER_PASS " + c["signed_sha256"] + " " + str(c["signed_size"])
    except (control.BootstrapKeyError, control.Invalid, OSError, ValueError, TypeError,
            KeyError, AttributeError, subprocess.SubprocessError, DeliveryUnavailable):
        return "BRIDGE_SIGNED_ARTIFACT_TRANSFER_RECONCILE_REQUIRED"
