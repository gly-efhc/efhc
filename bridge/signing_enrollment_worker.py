"""Fixed GnuPG enrollment worker; no network or arbitrary path inputs."""
from __future__ import annotations

import fcntl
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path("/var/lib/efhc-signing-enrollment")
LIMIT = 131072
FPR = re.compile(r"[A-F0-9]{40}")
PASS = re.compile(rb"[ -~]{20,128}")
GPG = "/usr/bin/gpg"
GPGCONF = "/usr/bin/gpgconf"
DUMMY = b"EFHC signing enrollment self-check only\n"


class EnrollmentError(RuntimeError):
    pass


def protected(path: Path, *, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise EnrollmentError("storage unavailable")


def sync_directory(path: Path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_atomic(path: Path, data: bytes):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
            sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def json_bytes(value):
    return json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def gpg(home: Path, args, password=None, data=None):
    command = [GPG, "--no-options", "--homedir", str(home),
               "--batch", "--yes", "--no-tty"]
    fd = None
    try:
        if password is not None:
            fd, writer = os.pipe()
            try:
                os.write(writer, password + b"\n")
            finally:
                os.close(writer)
            command += ["--pinentry-mode", "loopback", "--passphrase-fd", str(fd)]
        result = subprocess.run(command + list(args), input=data,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                pass_fds=() if fd is None else (fd,),
                                timeout=45, check=True,
                                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        if len(result.stdout) > LIMIT:
            raise EnrollmentError("unexpected output")
        return result.stdout
    finally:
        if fd is not None:
            os.close(fd)


def kill_agent(home):
    try:
        subprocess.run([GPGCONF, "--homedir", str(home), "--kill", "gpg-agent"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def fingerprint(home, secret=False):
    output = gpg(home, ["--with-colons", "--list-secret-keys" if secret else "--list-keys"])
    rows = output.decode("ascii").splitlines()
    kind = "sec:" if secret else "pub:"
    if len([row for row in rows if row.startswith(kind)]) != 1:
        raise EnrollmentError("unexpected key inventory")
    fields = next(row for row in rows if row.startswith(kind)).split(":")
    if fields[3] != "22" or "s" not in fields[11].lower():
        raise EnrollmentError("unexpected signing algorithm")
    values = [row.split(":")[9] for row in rows if row.startswith("fpr:")]
    if len(values) != 1 or not FPR.fullmatch(values[0]):
        raise EnrollmentError("unexpected fingerprint")
    return values[0]


def encrypted_archive(root, password):
    if not PASS.fullmatch(password):
        raise EnrollmentError("invalid passphrase")
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        work = Path(scratch)
        source, restored, verifier = [work / name for name in ("source", "restored", "verify")]
        for home in (source, restored, verifier):
            home.mkdir(mode=0o700)
        try:
            gpg(source, ["--quick-generate-key", "EFHC RELEASE signing",
                         "ed25519", "sign", "0"], password)
            identity = fingerprint(source, secret=True)
            private = gpg(source, ["--armor", "--export-secret-keys", identity], password)
            public = gpg(source, ["--armor", "--export", identity])
            revocation = source / "openpgp-revocs.d" / (identity + ".rev")
            protected(revocation)
            revocation_bytes = revocation.read_bytes()
            if not (private.startswith(b"-----BEGIN PGP PRIVATE KEY BLOCK-----")
                    and public.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----")
                    and b"-----BEGIN PGP PUBLIC KEY BLOCK-----" in revocation_bytes
                    and 0 < len(revocation_bytes) < LIMIT):
                raise EnrollmentError("missing key backup component")
            components = {
                "private-key.asc": private, "public-key.asc": public,
                "fingerprint.txt": (identity + "\n").encode("ascii"),
                "revocation-certificate.rev": revocation_bytes,
            }
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w:gz") as bundle:
                for name, data in components.items():
                    item = tarfile.TarInfo(name)
                    item.size = len(data)
                    item.mode = 0o600
                    bundle.addfile(item, io.BytesIO(data))
            plaintext = archive.getvalue()
            encrypted = gpg(source, ["--no-symkey-cache", "--cipher-algo", "AES256",
                                     "--compress-algo", "none", "--symmetric",
                                     "--output", "-"], password, plaintext)
            if not 0 < len(encrypted) <= LIMIT:
                raise EnrollmentError("invalid encrypted backup")
            recovered = gpg(restored, ["--no-symkey-cache", "--decrypt"], password, encrypted)
            if recovered != plaintext:
                raise EnrollmentError("backup integrity mismatch")
            with tarfile.open(fileobj=io.BytesIO(recovered), mode="r:gz") as bundle:
                if set(bundle.getnames()) != set(components):
                    raise EnrollmentError("backup inventory mismatch")
                values = {name: bundle.extractfile(name).read() for name in components}
            if values != components:
                raise EnrollmentError("backup component mismatch")
            gpg(restored, ["--import"], data=values["private-key.asc"])
            if fingerprint(restored, secret=True) != identity:
                raise EnrollmentError("restored identity mismatch")
            gpg(verifier, ["--import"], data=values["public-key.asc"])
            if fingerprint(verifier) != identity:
                raise EnrollmentError("verification identity mismatch")
            dummy = work / "dummy"
            signature = work / "dummy.sig"
            dummy.write_bytes(DUMMY)
            gpg(restored, ["--local-user", identity, "--detach-sign",
                           "--output", str(signature), str(dummy)], password)
            status = gpg(verifier, ["--status-fd", "1", "--verify",
                                    str(signature), str(dummy)])
            marker = b"[GNUPG:] VALIDSIG " + identity.encode("ascii") + b" "
            if not any(row.startswith(marker) for row in status.splitlines()):
                raise EnrollmentError("restored signature mismatch")
            destination = root / "backup.tar.gz.gpg"
            write_atomic(destination, encrypted)
            protected(destination)
            if destination.read_bytes() != encrypted:
                raise EnrollmentError("backup storage mismatch")
            return identity, encrypted
        finally:
            for home in (source, restored, verifier):
                kill_agent(home)



def command_bytes(argv, data=None):
    result = subprocess.run(argv, input=data, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=45, check=True,
                            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    if len(result.stdout) > LIMIT:
        raise EnrollmentError("unexpected output")
    return result.stdout


def recipient_request(data):
    if not 0 < len(data) <= 2048:
        raise EnrollmentError("invalid recipient")
    value = json.loads(data)
    if not isinstance(value, dict) or set(value) != {"public", "fingerprint"}:
        raise EnrollmentError("invalid recipient")
    public = value["public"]
    expected = value["fingerprint"]
    if (not isinstance(public, str) or not isinstance(expected, str)
            or not re.fullmatch(r"ssh-rsa [A-Za-z0-9+/=]{500,1000}", public)
            or not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", expected)):
        raise EnrollmentError("invalid recipient")
    observed = command_bytes(["/usr/bin/ssh-keygen", "-lf", "-", "-E", "sha256"],
                             (public + "\n").encode("ascii")).decode("ascii").split()
    if len(observed) < 3 or observed[0] != "4096" or observed[1] != expected:
        raise EnrollmentError("recipient mismatch")
    return public, expected


def cms_encrypted_archive(root, public, expected):
    # Recheck the exact provided RSA recipient before generating a GPG key.
    recipient_request(json_bytes({"public": public, "fingerprint": expected}))
    import secrets
    password = secrets.token_urlsafe(32).encode("ascii")
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        work = Path(scratch)
        source, restored, verifier = [work / name for name in ("source", "restored", "verify")]
        for home in (source, restored, verifier):
            home.mkdir(mode=0o700)
        try:
            # The SSH public key is used only as an encryption recipient.
            ssh_public = work / "recipient.pub"
            ssh_public.write_text(public + "\n", encoding="ascii")
            spki = command_bytes(["/usr/bin/ssh-keygen", "-e", "-m", "PKCS8",
                                  "-f", str(ssh_public)])
            spki_file = work / "recipient.pem"
            spki_file.write_bytes(spki)
            issuer = work / "issuer.key"
            certificate = work / "recipient.crt"
            command_bytes(["/usr/bin/openssl", "genpkey", "-algorithm", "ED25519",
                           "-out", str(issuer)])
            command_bytes(["/usr/bin/openssl", "x509", "-new", "-force_pubkey",
                           str(spki_file), "-key", str(issuer), "-subj",
                           "/CN=EFHC backup encryption recipient", "-days", "1",
                           "-out", str(certificate)])
            if command_bytes(["/usr/bin/openssl", "x509", "-in", str(certificate),
                              "-pubkey", "-noout"]) != spki:
                raise EnrollmentError("recipient certificate mismatch")

            gpg(source, ["--quick-generate-key", "EFHC RELEASE signing",
                         "ed25519", "sign", "0"], password)
            identity = fingerprint(source, secret=True)
            private = gpg(source, ["--armor", "--export-secret-keys", identity], password)
            public_gpg = gpg(source, ["--armor", "--export", identity])
            revocation = source / "openpgp-revocs.d" / (identity + ".rev")
            protected(revocation)
            revocation_bytes = revocation.read_bytes()
            if not (private.startswith(b"-----BEGIN PGP PRIVATE KEY BLOCK-----")
                    and public_gpg.startswith(b"-----BEGIN PGP PUBLIC KEY BLOCK-----")
                    and b"-----BEGIN PGP PUBLIC KEY BLOCK-----" in revocation_bytes):
                raise EnrollmentError("missing backup component")

            gpg(restored, ["--import"], data=private)
            gpg(verifier, ["--import"], data=public_gpg)
            if fingerprint(restored, secret=True) != identity or fingerprint(verifier) != identity:
                raise EnrollmentError("restored identity mismatch")
            dummy = work / "dummy"
            signature = work / "dummy.sig"
            dummy.write_bytes(DUMMY)
            gpg(restored, ["--local-user", identity, "--detach-sign",
                           "--output", str(signature), str(dummy)], password)
            status = gpg(verifier, ["--status-fd", "1", "--verify",
                                    str(signature), str(dummy)])
            marker = b"[GNUPG:] VALIDSIG " + identity.encode("ascii") + b" "
            if not any(row.startswith(marker) for row in status.splitlines()):
                raise EnrollmentError("restored signature mismatch")

            components = {
                "private-key.asc": private, "public-key.asc": public_gpg,
                "fingerprint.txt": (identity + "\n").encode("ascii"),
                "revocation-certificate.rev": revocation_bytes,
                "inner-passphrase.txt": password + b"\n",
                "README.txt": (
                    "EFHC RELEASE signing backup. Keep the original RSA SSH private "
                    "key even after server access is rotated. To recover, work in a "
                    "protected directory. Make a COPY of the SSH private key and "
                    "convert only that copy to PEM with ssh-keygen -p -m PEM. "
                    "Decrypt: openssl cms -decrypt -binary -inform DER "
                    "-in EFHC_RELEASE_SIGNING_BACKUP.tar.gz.cms -inkey COPY.pem "
                    "| tar -xzf -. Import private-key.asc with GnuPG; the separate "
                    "inner GPG passphrase is inside this encrypted archive. Verify "
                    "the public fingerprint independently. Never expose decrypted files.\n"
                ).encode("ascii"),
            }
            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w:gz") as bundle:
                for name, data in components.items():
                    item = tarfile.TarInfo(name)
                    item.size = len(data)
                    item.mode = 0o600
                    bundle.addfile(item, io.BytesIO(data))
            encrypted = command_bytes([
                "/usr/bin/openssl", "cms", "-encrypt", "-binary", "-aes-256-gcm",
                "-outform", "DER", "-recip", str(certificate),
                "-keyopt", "rsa_padding_mode:oaep",
                "-keyopt", "rsa_oaep_md:sha256",
                "-keyopt", "rsa_mgf1_md:sha256",
            ], archive.getvalue())
            info = command_bytes(["/usr/bin/openssl", "cms", "-cmsout", "-print",
                                  "-inform", "DER"], encrypted)
            if not all(marker in info for marker in (
                    b"id-smime-ct-authEnvelopedData", b"rsaesOaep",
                    b"aes-256-gcm", b"sha256")):
                raise EnrollmentError("CMS algorithm mismatch")
            if not 0 < len(encrypted) <= LIMIT:
                raise EnrollmentError("invalid CMS backup")
            destination = root / "backup.tar.gz.cms"
            write_atomic(destination, encrypted)
            protected(destination)
            if destination.read_bytes() != encrypted:
                raise EnrollmentError("backup storage mismatch")
            return identity, encrypted
        finally:
            for home in (source, restored, verifier):
                kill_agent(home)


def ready(root):
    state = root / "state.json"
    if not state.exists():
        return {"status": "NOT_STARTED"}, b""
    protected(state)
    if state.stat().st_size > 1024:
        raise EnrollmentError("invalid state")
    data = json.loads(state.read_bytes())
    if data == {"status": "STARTED"}:
        return {"status": "RECONCILE_REQUIRED"}, b""
    if (set(data) not in ({"status", "fingerprint", "sha256", "size"},
                         {"status", "fingerprint", "sha256", "size", "format"})
            or ("format" in data and data["format"] != "CMS")
            or data["status"] != "READY" or not FPR.fullmatch(data["fingerprint"])
            or not re.fullmatch(r"[a-f0-9]{64}", data["sha256"])
            or type(data["size"]) is not int or not 0 < data["size"] <= LIMIT):
        raise EnrollmentError("invalid state")
    backup = root / ("backup.tar.gz.cms" if data.get("format") == "CMS"
                     else "backup.tar.gz.gpg")
    protected(backup)
    if backup.stat().st_size != data["size"]:
        raise EnrollmentError("backup integrity mismatch")
    raw = backup.read_bytes()
    if hashlib.sha256(raw).hexdigest() != data["sha256"]:
        raise EnrollmentError("backup integrity mismatch")
    return data, raw


def operate(root, action, password=b""):
    root.mkdir(mode=0o700, exist_ok=True)
    protected(root, directory=True)
    fd = os.open(root / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise EnrollmentError("storage unavailable")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data, backup = ready(root)
        if action == "status":
            return data, b""
        if action == "download":
            return data, backup
        if action == "create-cms":
            public, expected = recipient_request(password)
        elif action != "create" or not PASS.fullmatch(password):
            raise EnrollmentError("invalid request")
        if data["status"] != "NOT_STARTED":
            return data, b""  # no generation/replay on repeated create
        if ((root / "backup.tar.gz.gpg").exists() or
                (root / "backup.tar.gz.cms").exists()):
            raise EnrollmentError("review existing backup")
        write_atomic(root / "state.json", json_bytes({"status": "STARTED"}))
        if action == "create-cms":
            identity, encrypted = cms_encrypted_archive(root, public, expected)
        else:
            identity, encrypted = encrypted_archive(root, password)
        data = {"status": "READY", "fingerprint": identity,
                "sha256": hashlib.sha256(encrypted).hexdigest(), "size": len(encrypted)}
        if action == "create-cms":
            data["format"] = "CMS"
        write_atomic(root / "state.json", json_bytes(data))
        meta, backup = ready(root)
        return (meta, b"") if action == "create-cms" else (meta, backup)
    finally:
        os.close(fd)



def inspect_state(root):
    # Read-only diagnostic: absent storage stays absent; no lock or write.
    try:
        root.lstat()
    except FileNotFoundError:
        return {"status": "NOT_STARTED"}, b""
    protected(root, directory=True)
    if not (root / "state.json").exists():
        if any(path.name != "lock" for path in root.iterdir()):
            return {"status": "RECONCILE_REQUIRED"}, b""
        return {"status": "NOT_STARTED"}, b""
    meta, _ = ready(root)
    return meta, b""


def main():
    # The fixed SSH command supplies only action and validated expiry.
    if (len(sys.argv) != 3 or os.geteuid() != 0
            or sys.argv[1] not in {"create", "status", "download", "inspect", "create-cms"}
            or not re.fullmatch(r"[0-9]{10}", sys.argv[2])
            or not 0 < int(sys.argv[2]) - time.time() <= 900):
        raise EnrollmentError("request unavailable")
    action = sys.argv[1]
    password = sys.stdin.buffer.read(2049 if action == "create-cms" else 130)
    if action == "create-cms":
        recipient_request(password)
    elif action == "create":
        if not password.endswith(b"\n") or not PASS.fullmatch(password[:-1]):
            raise EnrollmentError("request unavailable")
        password = password[:-1]
    elif password:
        raise EnrollmentError("request unavailable")
    if action == "inspect":
        meta, data = inspect_state(ROOT)
    else:
        meta, data = operate(ROOT, action, password)
    sys.stdout.buffer.write(json_bytes(meta) + b"\n" + data)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        main()
    except (EnrollmentError, OSError, ValueError, subprocess.SubprocessError):
        # Never emit GPG diagnostics, inputs, or paths to remote logs.
        raise SystemExit(1) from None
