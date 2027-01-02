"""Explicit one-shot signer. Owner materials never leave protected temporary storage."""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import time

from bridge.signing_enrollment_worker import (
    EnrollmentError, FPR, PASS, fingerprint, gpg, kill_agent,
)

LIMIT = 128 * 1024 * 1024
HEX40 = re.compile(r"[0-9a-f]{40}", re.ASCII)
HEX64 = re.compile(r"[0-9a-f]{64}", re.ASCII)
SFX = "SFX_EFHC_0001.run"
RELEASE_VERSION = "1.0.0"
ZIP = "EFHC_Bot_v" + RELEASE_VERSION.replace(".", "_") + ".zip"
BUNDLE = {SFX, SFX + ".sha256", "SFX_MANIFEST.json", ZIP + ".sha256",
          "PACKAGING_EVIDENCE.json", "SOURCE_PROVENANCE.json", "sfx_verify.py"}
BACKUP = {"private-key.asc", "public-key.asc", "fingerprint.txt",
          "revocation-certificate.rev", "inner-passphrase.txt", "README.txt"}
CONFIG_HASHES = {"claim", "artifact_sha256", "backup_sha256", "sfx_sha256",
                 "inner_zip_sha256", "manifest_sha256"}
CONFIG_GIT = {"source_sha", "source_tree", "base_sha", "public_sha", "backend_sha",
              "verifier_blob_sha"}
CONFIG_SIZES = {"artifact_size", "backup_size", "sfx_bytes", "inner_zip_bytes"}
COMMAND_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
MIGRATION_CLASSES = {"NO_DATABASE_CHANGE", "ADDITIVE_APPROVED_TABLES"}


def numbered_bundle(series):
    # Series 0001–0005 used a legacy, unnumbered inner ZIP. New signed
    # releases use the canonical four-part release identity.
    return int(series) >= 6


def legacy_predecessor(c):
    if (c.get("version"), c.get("series")) == ("1.0.2", "0007"):
        return {
            "version": "1.0.2",
            "series": "0006",
            "source_commit": "9f22b22bbb2627f68b0b39e7b2bda2c2db53be2a",
            "zip_sha256": "2ffe76b511655701a4541c728f743616a4fd34842290115a2c2ef34b61885244",
            "manifest_sha256": "8c25f988aec4d48067cce5d3efaf51d604c7bd1da82aa779ce98407f19c0745a",
            "signer_fingerprint": "E736775540D72A4F455D1E57C19722803B9A1687"
        }
    if (c.get("version"), c.get("series")) != ("1.0.2", "0006"):
        raise ValueError()
    return {
        "version": "1.0.2", "series": "0005",
        "source_commit": "25ea6bc3c41f45a7c0150e5a5bea912e6f3228a7",
        "zip_sha256": "341a332eca5cf685326c0777600cbaaa4a5e5da4f9ad95a4bdc803b4bcf2fbc2",
        "manifest_sha256": "aaa59ad16e1fa26ebdae855b36331d37f763c90dff0ff07169ac2b056266c7b0",
        "signer_fingerprint": "E736775540D72A4F455D1E57C19722803B9A1687",
    }


def release_names(c):
    explicit = ("version" in c, "series" in c)
    if explicit[0] != explicit[1]:
        raise ValueError()
    version = c.get("version", "1.0.0")
    series = c.get("series", "0001")
    if (not isinstance(version, str) or not isinstance(series, str)
            or not re.fullmatch(r"(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})", version, re.ASCII)
            or not re.fullmatch(r"0[0-9]{3}", series, re.ASCII) or series == "0000"):
        raise ValueError()
    sfx = "SFX_EFHC_" + series + ".run"
    identity = version + ("." + series if numbered_bundle(series) else "")
    zip_name = "EFHC_Bot_v" + identity.replace(".", "_") + ".zip"
    bundle_names = {sfx, sfx + ".sha256", "SFX_MANIFEST.json", zip_name + ".sha256",
                    "PACKAGING_EVIDENCE.json", "SOURCE_PROVENANCE.json", "sfx_verify.py"}
    return version, series, sfx, zip_name, bundle_names


def migration_class(c):
    value = c.get("migration_class", "NO_DATABASE_CHANGE")
    if not isinstance(value, str) or value not in MIGRATION_CLASSES:
        raise ValueError()
    return value


def config(raw):
    value = json.loads(raw)
    keys = CONFIG_HASHES | CONFIG_GIT | CONFIG_SIZES | {"expires_at", "fingerprint"}
    if (not isinstance(value, dict) or not keys <= set(value)
            or set(value) - keys - {"version", "series", "migration_class"}):
        raise ValueError()
    release_names(value)
    migration_class(value)
    if (any(not HEX64.fullmatch(value[k]) for k in CONFIG_HASHES)
            or any(not HEX40.fullmatch(value[k]) for k in CONFIG_GIT)
            or not FPR.fullmatch(value["fingerprint"])
            or any(type(value[k]) is not int or not 0 < value[k] <= LIMIT
                   for k in CONFIG_SIZES)
            or value["backup_size"] > 131072
            or type(value["expires_at"]) is not int
            or not 0 < value["expires_at"] - time.time() <= 1800):
        raise ValueError()
    return value


def sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def git_hash(kind, data):
    return hashlib.sha1((kind + " " + str(len(data))).encode("ascii") + b"\0" + data).hexdigest()


def checked_members(archive, destination, allowed, limits):
    destination.mkdir(mode=0o700)
    seen = set()
    total = 0
    with tarfile.open(archive, mode="r|gz") as bundle:
        for member in bundle:
            name = member.name
            if (name not in allowed or name in seen or not member.isreg()
                    or not 0 < member.size <= limits.get(name, 1024 * 1024)):
                raise ValueError()
            total += member.size
            if total > LIMIT:
                raise ValueError()
            source = bundle.extractfile(member)
            if source is None:
                raise ValueError()
            target = destination / name
            with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
                remaining = member.size
                while remaining:
                    data = source.read(min(65536, remaining))
                    if not data:
                        raise ValueError()
                    output.write(data)
                    remaining -= len(data)
            seen.add(name)
    if seen != allowed:
        raise ValueError()


def check_bundle(bundle, c):
    version, series, sfx, zip_name, _ = release_names(c)
    run = bundle / sfx
    if (run.stat().st_size != c["sfx_bytes"] or sha(run) != c["sfx_sha256"]
            or sha(bundle / "SFX_MANIFEST.json") != c["manifest_sha256"]
            or git_hash("blob", (bundle / "sfx_verify.py").read_bytes()) != c["verifier_blob_sha"]):
        raise ValueError()
    for name, digest in ((sfx, c["sfx_sha256"]), (zip_name, c["inner_zip_sha256"])):
        sidecar = (bundle / (name + ".sha256")).read_text("ascii")
        if sidecar != digest + "  " + name + "\n":
            raise ValueError()
    manifest = json.loads((bundle / "SFX_MANIFEST.json").read_bytes())
    expected_manifest = {
        "schema": 1, "version": version, "release_sha": c["source_sha"],
        "public_sha": c["public_sha"], "backend_sha": c["backend_sha"],
        "zip_name": zip_name, "zip_sha256": c["inner_zip_sha256"],
        "zip_bytes": c["inner_zip_bytes"],
        "update_policy": {"database_migration_class": migration_class(c)},
    }
    if numbered_bundle(series):
        expected_manifest["series"] = series
        if (version, series) in {("1.0.2", "0006"), ("1.0.2", "0007")}:
            expected_manifest["legacy_predecessor"] = legacy_predecessor(c)
    if (set(manifest) != set(expected_manifest) | {"platform"}
            or any(manifest[k] != v for k, v in expected_manifest.items())
            or not isinstance(manifest["platform"], str) or not manifest["platform"]):
        raise ValueError()
    evidence = json.loads((bundle / "PACKAGING_EVIDENCE.json").read_bytes())
    expected_evidence = {
        "status": "UNSIGNED_OFFICIAL_CANDIDATE", "version": version, "series": series,
        "source_sha": c["source_sha"], "source_tree": c["source_tree"],
        "base_sha": c["base_sha"], "public_sha": c["public_sha"], "backend_sha": c["backend_sha"],
        "sfx_sha256": c["sfx_sha256"], "sfx_bytes": c["sfx_bytes"],
        "inner_zip": zip_name, "inner_zip_sha256": c["inner_zip_sha256"],
        "inner_zip_bytes": c["inner_zip_bytes"], "layout": "PASS", "makeself": "2.5.0",
        "inner_verify": "PASS", "check_extract": "PASS", "signature": "NOT_CREATED",
        "inspect": "AFTER_SIGNATURE", "runtime": "NOT_RUN", "publication": "NOT_PUBLISHED",
    }
    if (set(evidence) != set(expected_evidence) | {"inventory"}
            or any(evidence[k] != v for k, v in expected_evidence.items())):
        raise ValueError()
    inventory = evidence["inventory"]
    if (not isinstance(inventory, dict) or not 0 < len(inventory) <= 32
            or inventory.get(zip_name) != c["inner_zip_sha256"]
            or any(not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", k)
                   or not HEX64.fullmatch(v) for k, v in inventory.items())):
        raise ValueError()
    provenance = json.loads((bundle / "SOURCE_PROVENANCE.json").read_bytes())
    if (set(provenance) != {"patch", "source_commit_raw", "source_tree", "build_evidence"}
            or provenance["source_tree"] != c["source_tree"]
            or provenance["build_evidence"] != evidence
            or git_hash("commit", provenance["source_commit_raw"].encode("utf-8")) != c["source_sha"]
            or not provenance["source_commit_raw"].startswith(
                "tree " + c["source_tree"] + "\nparent " + c["base_sha"] + "\n")):
        raise ValueError()


class PinnedTransport:
    def __init__(self, control, host, expected, host_pin, c, known, identity):
        if (not control.match(control.FINGERPRINT, expected)
                or not control.match(control.FINGERPRINT, host_pin) or "%" in host):
            raise ValueError()
        address = str(ipaddress.ip_address(host))
        candidate = control.scan_host_key(address)
        if candidate is None or not hmac.compare_digest(candidate[0], host_pin):
            raise ValueError()
        os.fchmod(known.fileno(), 0o600)
        known.write(address.encode("ascii") + b" " + candidate[1])
        known.flush()
        self.argv = control.bootstrap_ssh_argv(address, identity, known.name)
        self.worker = Path(__file__).with_name("artifact_signer_transport.py").read_text()
        self.c = c

    def command(self, action, size, digest):
        argv = list(self.argv)
        argv[-1] = "/usr/bin/python3 -I -c " + shlex.quote(self.worker)
        argv[-1] += " " + " ".join((action, self.c["claim"], str(self.c["expires_at"]),
                                   str(size), digest))
        return argv

    def request(self, action, size, digest, source=None, destination=None, marker=None):
        proc = subprocess.Popen(self.command(action, size, digest),
                                stdin=source if source is not None else subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                close_fds=True, env=COMMAND_ENV)
        try:
            deadline = min(time.monotonic() + 180,
                           time.monotonic() + self.c["expires_at"] - time.time())
            remaining = size if destination is not None else len(marker)
            received = hashlib.sha256()
            chunks = bytearray()
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    wait = deadline - time.monotonic()
                    if wait <= 0 or not selector.select(wait):
                        raise ValueError()
                    chunk = os.read(proc.stdout.fileno(), min(65536, remaining + 1))
                    if not chunk:
                        break
                    if len(chunk) > remaining:
                        raise ValueError()
                    remaining -= len(chunk)
                    if destination is not None:
                        destination.write(chunk)
                        received.update(chunk)
                    else:
                        chunks.extend(chunk)
            if (remaining or proc.wait(timeout=max(0.001, deadline - time.monotonic())) != 0
                    or (destination is not None and not hmac.compare_digest(received.hexdigest(), digest))
                    or (destination is None and bytes(chunks) != marker)):
                raise ValueError()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()


def command(args):
    subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=90, check=True, env=COMMAND_ENV)


def cms_decrypt(encrypted, decrypted, pem):
    # Only OpenSSL parses and decrypts CMS. Examine a bounded prefix of its
    # standard diagnostic representation, never dump ciphertext to logs/memory.
    proc = subprocess.Popen(
        ["/usr/bin/openssl", "cms", "-cmsout", "-print", "-inform", "DER", "-in", str(encrypted)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        env=COMMAND_ENV)
    try:
        wanted = (b"id-smime-ct-authEnvelopedData", b"rsaesOaep", b"aes-256-gcm", b"sha256")
        prefix = bytearray()
        deadline = time.monotonic() + 15
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            while len(prefix) < 32768 and not all(x in prefix for x in wanted):
                wait = deadline - time.monotonic()
                if wait <= 0 or not selector.select(wait):
                    raise ValueError()
                chunk = os.read(proc.stdout.fileno(), min(4096, 32768 - len(prefix)))
                if not chunk:
                    break
                prefix.extend(chunk)
        if not all(x in prefix for x in wanted):
            raise ValueError()
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdout.close()
    command(["/usr/bin/openssl", "cms", "-decrypt", "-binary", "-inform", "DER",
             "-in", str(encrypted), "-inkey", str(pem), "-out", str(decrypted)])
    if not 0 < decrypted.stat().st_size <= encrypted.stat().st_size:
        raise ValueError()


def sign_exact(bundle, key, work, c):
    _, _, sfx, _, _ = release_names(c)
    source, verifier = work / "gnupg", work / "verify"
    for home in (source, verifier):
        home.mkdir(mode=0o700)
    try:
        password = (key / "inner-passphrase.txt").read_bytes()
        if not password.endswith(b"\n") or not PASS.fullmatch(password[:-1]):
            raise ValueError()
        identity = c["fingerprint"]
        if (key / "fingerprint.txt").read_text("ascii") != identity + "\n":
            raise ValueError()
        gpg(source, ["--import"], data=(key / "private-key.asc").read_bytes())
        gpg(verifier, ["--import"], data=(key / "public-key.asc").read_bytes())
        if fingerprint(source, secret=True) != identity or fingerprint(verifier) != identity:
            raise ValueError()
        run = bundle / sfx
        signature = bundle / (sfx + ".sig")
        if sha(run) != c["sfx_sha256"]:
            raise ValueError()
        gpg(source, ["--local-user", identity + "!", "--detach-sign",
                     "--output", str(signature), str(run)], password[:-1])
        status = gpg(verifier, ["--status-fd", "1", "--verify", str(signature), str(run)])
        marker = b"[GNUPG:] VALIDSIG " + identity.encode("ascii") + b" "
        if not any(row.startswith(marker) for row in status.splitlines()):
            raise ValueError()
        public = bundle / "RELEASE-trusted.gpg"
        public.write_bytes(gpg(verifier, ["--export", identity]))
        (bundle / "RELEASE-fingerprint.txt").write_text(identity + "\n", encoding="ascii")
        evidence = {"status": "SIGNED_CANDIDATE", "fingerprint": identity,
                    "sfx_sha256": c["sfx_sha256"], "signature_sha256": sha(signature),
                    "keyring_sha256": sha(public), "source_sha": c["source_sha"],
                    "verification": "DETACHED_VALID", "inspect": "AFTER_SIGNATURE_NOT_RUN",
                    "runtime": "NOT_RUN", "publication": "NOT_PUBLISHED"}
        if "version" in c:
            evidence.update(version=c["version"], series=c["series"])
        (bundle / "SIGNING_EVIDENCE.json").write_text(
            json.dumps(evidence, sort_keys=True, indent=2) + "\n", encoding="ascii")
    finally:
        for home in (source, verifier):
            kill_agent(home)
            shutil.rmtree(home)


def authorized_sign(control, expected, host, host_pin, raw):
    try:
        c = config(raw)
        _, _, sfx, _, bundle_names = release_names(c)
        if not control.match(control.FINGERPRINT, expected):
            raise ValueError()
        with tempfile.TemporaryDirectory(prefix="efhc-authorized-signing-") as name:
            work = Path(name)
            with control.verified_bootstrap_identity(expected) as identity:
                with tempfile.NamedTemporaryFile(mode="w+b") as known:
                    transport = PinnedTransport(control, host, expected, host_pin, c, known, identity)
                    transport.request("claim", c["artifact_size"], c["artifact_sha256"],
                                      marker=b"CLAIMED\n")
                    artifact, backup = work / "artifact.cms", work / "backup.cms"
                    for path, action, size, digest in (
                            (artifact, "read-artifact", c["artifact_size"], c["artifact_sha256"]),
                            (backup, "read-backup", c["backup_size"], c["backup_sha256"])):
                        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as sink:
                            transport.request(action, size, digest, destination=sink)
                    pem = work / "recipient.pem"
                    with os.fdopen(os.open(pem, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as sink:
                        with open(identity, "rb") as source:
                            shutil.copyfileobj(source, sink)
                    command(["/usr/bin/ssh-keygen", "-p", "-m", "PEM", "-N", "", "-P", "", "-f", str(pem)])
                    plain_artifact, plain_backup = work / "artifact.tar.gz", work / "backup.tar.gz"
                    try:
                        cms_decrypt(artifact, plain_artifact, pem)
                        cms_decrypt(backup, plain_backup, pem)
                    finally:
                        pem.unlink(missing_ok=True)
                    bundle, key = work / "bundle", work / "key"
                    checked_members(plain_artifact, bundle, bundle_names, {sfx: LIMIT})
                    check_bundle(bundle, c)
                    checked_members(plain_backup, key, BACKUP, {name: 131072 for name in BACKUP})
                    plain_backup.unlink()
                    try:
                        sign_exact(bundle, key, work, c)
                    finally:
                        shutil.rmtree(key)
                    signed = work / "signed.tar.gz"
                    names = bundle_names | {sfx + ".sig", "RELEASE-trusted.gpg",
                                      "RELEASE-fingerprint.txt", "SIGNING_EVIDENCE.json"}
                    if {p.name for p in bundle.iterdir()} != names:
                        raise ValueError()
                    with tarfile.open(signed, "w:gz") as archive:
                        for name in sorted(names):
                            archive.add(bundle / name, arcname=name, recursive=False)
                    size, digest = signed.stat().st_size, sha(signed)
                    if not 0 < size <= LIMIT:
                        raise ValueError()
                    with signed.open("rb") as source:
                        transport.request("store-signed", size, digest, source=source, marker=b"STORED\n")
                    return "BRIDGE_SIGNER_SIGNED " + json.dumps(
                        {"claim": c["claim"], "sha256": digest, "size": size,
                         "sfx_sha256": c["sfx_sha256"], "fingerprint": c["fingerprint"]},
                        separators=(",", ":"))
    except (control.BootstrapKeyError, control.Invalid, EnrollmentError,
            OSError, ValueError, TypeError, KeyError, AttributeError, tarfile.TarError,
            subprocess.SubprocessError):
        return "BRIDGE_SIGNER_RECONCILE_REQUIRED"


def signer_status(control, expected, host, host_pin, raw):
    try:
        c = config(raw)
        with control.verified_bootstrap_identity(expected) as identity:
            with tempfile.NamedTemporaryFile(mode="w+b") as known:
                transport = PinnedTransport(control, host, expected, host_pin, c, known, identity)
                argv = transport.command("status", c["artifact_size"], c["artifact_sha256"])
                result = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, timeout=60, check=True,
                                        env=COMMAND_ENV)
        if len(result.stdout) > 512:
            raise ValueError()
        value = json.loads(result.stdout)
        if value in ({"status": "NOT_STARTED"}, {"status": "RECONCILE_REQUIRED"}):
            pass
        elif (set(value) != {"status", "sha256", "size"} or value["status"] != "STORED"
                or not HEX64.fullmatch(value["sha256"]) or type(value["size"]) is not int
                or not 0 < value["size"] <= LIMIT):
            raise ValueError()
        return "BRIDGE_SIGNER_STATUS " + json.dumps(value, separators=(",", ":"))
    except (control.BootstrapKeyError, control.Invalid, OSError, ValueError, TypeError,
            KeyError, AttributeError, subprocess.SubprocessError):
        return "BRIDGE_SIGNER_STATUS RECONCILE_REQUIRED"
