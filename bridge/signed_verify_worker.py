"""Fixed root coordinator; all candidate execution occurs in a restricted BUILD unit."""
import grp
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

ROOT = Path("/var/lib/efhc-build-artifacts")
WORKSPACE = Path("/var/lib/efhc-build/workspace")
VERSION = "1.0.0"
SFX = "SFX_EFHC_0001.run"
ZIP = "EFHC_Bot_v" + VERSION.replace(".", "_") + ".zip"
MEMBERS = {SFX, SFX + ".sha256", "SFX_MANIFEST.json", ZIP + ".sha256",
           "PACKAGING_EVIDENCE.json", "SOURCE_PROVENANCE.json", "sfx_verify.py",
           SFX + ".sig", "RELEASE-trusted.gpg", "RELEASE-fingerprint.txt",
           "SIGNING_EVIDENCE.json"}
LIMIT = 128 * 1024 * 1024
HEX64 = re.compile(r"[a-f0-9]{64}", re.ASCII)
HEX40 = re.compile(r"[a-f0-9]{40}", re.ASCII)
FPR = re.compile(r"[A-F0-9]{40}", re.ASCII)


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
    return version, series, sfx, zip_name, bundle_names | {sfx + ".sig", "RELEASE-trusted.gpg", "RELEASE-fingerprint.txt", "SIGNING_EVIDENCE.json"}


def config(raw):
    c = json.loads(raw)
    hashes = {"claim", "signed_sha256", "sfx_sha256", "manifest_sha256", "inner_zip_sha256"}
    git = {"source_sha", "source_tree", "verifier_blob_sha"}
    sizes = {"signed_size", "sfx_bytes", "inner_zip_bytes"}
    keys = hashes | git | sizes | {"fingerprint", "expires_at"}
    if (not isinstance(c, dict) or set(c) not in (keys, keys | {"version", "series"})
            or any(not HEX64.fullmatch(c[k]) for k in hashes)
            or any(not HEX40.fullmatch(c[k]) for k in git)
            or not FPR.fullmatch(c["fingerprint"])
            or any(type(c[k]) is not int or not 0 < c[k] <= LIMIT for k in sizes)
            or type(c["expires_at"]) is not int
            or not 0 < c["expires_at"] - time.time() <= 1800):
        raise ValueError()
    release_names(c)
    return c


def protected(path, directory=False):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError()


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def blob(path):
    data = path.read_bytes()
    return hashlib.sha1(("blob " + str(len(data))).encode("ascii") + b"\0" + data).hexdigest()


def extract(source, target, gid, c=None):
    _, _, sfx, _, members = release_names(c or {})
    seen, total = set(), 0
    with tarfile.open(fileobj=source, mode="r|gz") as bundle:
        for member in bundle:
            name = member.name
            maximum = LIMIT if name == sfx else 8 * 1024 * 1024
            if (name not in members or name in seen or not member.isreg()
                    or not 0 < member.size <= maximum):
                raise ValueError()
            total += member.size
            if total > LIMIT:
                raise ValueError()
            stream = bundle.extractfile(member)
            if stream is None:
                raise ValueError()
            path = target / name
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
                remaining = member.size
                while remaining:
                    data = stream.read(min(65536, remaining))
                    if not data:
                        raise ValueError()
                    output.write(data)
                    remaining -= len(data)
                os.fchown(output.fileno(), 0, gid)
                os.fchmod(output.fileno(), 0o440)
            seen.add(name)
    if seen != members:
        raise ValueError()


def validate_inputs(path, c):
    version, series, sfx, zip_name, _ = release_names(c)
    if (digest(path / sfx) != c["sfx_sha256"]
            or (path / sfx).stat().st_size != c["sfx_bytes"]
            or digest(path / "SFX_MANIFEST.json") != c["manifest_sha256"]
            or blob(path / "sfx_verify.py") != c["verifier_blob_sha"]
            or (path / "RELEASE-fingerprint.txt").read_text("ascii") != c["fingerprint"] + "\n"):
        raise ValueError()
    if numbered_bundle(series):
        manifest = json.loads((path / "SFX_MANIFEST.json").read_bytes())
        pins = {"version": version, "series": series, "release_sha": c["source_sha"],
                "zip_name": zip_name, "zip_sha256": c["inner_zip_sha256"],
                "zip_bytes": c["inner_zip_bytes"]}
        if (version, series) in {("1.0.2", "0006"), ("1.0.2", "0007")}:
            pins["legacy_predecessor"] = legacy_predecessor(c)
        if any(manifest.get(key) != value for key, value in pins.items()):
            raise ValueError()
    receipt = json.loads((path / "SIGNING_EVIDENCE.json").read_bytes())
    expected = {"status": "SIGNED_CANDIDATE", "fingerprint": c["fingerprint"],
                "sfx_sha256": c["sfx_sha256"], "signature_sha256": digest(path / (sfx + ".sig")),
                "keyring_sha256": digest(path / "RELEASE-trusted.gpg"), "source_sha": c["source_sha"],
                "verification": "DETACHED_VALID", "inspect": "AFTER_SIGNATURE_NOT_RUN",
                "runtime": "NOT_RUN", "publication": "NOT_PUBLISHED"}
    if "version" in c:
        expected.update(version=c["version"], series=c["series"])
    if receipt != expected:
        raise ValueError()


# Only this fixed script is executed as the dedicated non-login BUILD account.
# The root coordinator never runs any candidate code.
SANDBOX = r'''
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

root = Path(sys.argv[1])
output = Path(sys.argv[2])
c = json.loads(sys.argv[3])
if os.geteuid() == 0:
    raise SystemExit(1)
name = "SFX_EFHC_" + c.get("series", "0001") + ".run"
series = c.get("series", "0001")
identity = c.get("version", "1.0.0") + ("." + series if int(series) >= 6 else "")
zip_name = "EFHC_Bot_v" + identity.replace(".", "_") + ".zip"
artifact = root / name
def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()
data = (root / "sfx_verify.py").read_bytes()
blob = hashlib.sha1(("blob " + str(len(data))).encode("ascii") + b"\0" + data).hexdigest()
if blob != c["verifier_blob_sha"] or digest(artifact) != c["sfx_sha256"]:
    raise SystemExit(1)
env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": str(output), "TMPDIR": str(output)}
def run(args):
    subprocess.run(args, cwd=output, env=env, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=60, check=True)
# Canonical inspector authenticates snapshot, checks Makeself, then invokes
# only --inspect. It does not receive an ENV file or apply command.
run(["/usr/bin/python3", "-I", str(root / "sfx_verify.py"), "inspect", str(artifact),
     "--checksum", str(root / (name + ".sha256")), "--signature", str(root / (name + ".sig")),
     "--keyring", str(root / "RELEASE-trusted.gpg"), "--fingerprint", c["fingerprint"]])
target = output / "extract"
run(["/bin/bash", str(artifact), "--noexec", "--target", str(target)])
inventory = json.loads((root / "PACKAGING_EVIDENCE.json").read_bytes())["inventory"]
actual = {}
for path in target.iterdir():
    if not stat.S_ISREG(path.lstat().st_mode):
        raise SystemExit(1)
    actual[path.name] = digest(path)
if (actual != inventory or actual.get(zip_name) != c["inner_zip_sha256"]
        or (target / zip_name).stat().st_size != c["inner_zip_bytes"]
        or actual.get("SFX_MANIFEST.json") != c["manifest_sha256"]
        or digest(artifact) != c["sfx_sha256"]):
    raise SystemExit(1)
print("VERIFIED")
'''


def verify(c):
    _, _, sfx, _, _ = release_names(c)
    protected(ROOT, directory=True)
    claim = ROOT / c["claim"]
    protected(claim, directory=True)
    signing = claim / "signing"
    protected(signing, directory=True)
    archive = signing / "signed.tar.gz"
    protected(archive)
    if archive.stat().st_size != c["signed_size"] or digest(archive) != c["signed_sha256"]:
        raise ValueError()
    if (signing / "verification.started").exists():
        raise ValueError()
    with (signing / "verification.started").open("xb") as marker:
        marker.write(b"STARTED\n")
        marker.flush()
        os.fsync(marker.fileno())
    fd = os.open(signing, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    if not os.path.ismount(WORKSPACE):
        raise ValueError()
    workspace_info = WORKSPACE.lstat()
    if not stat.S_ISDIR(workspace_info.st_mode) or workspace_info.st_uid != 0 or workspace_info.st_mode & 0o022:
        raise ValueError()
    import pwd
    uid = pwd.getpwnam("efhc-build").pw_uid
    gid = grp.getgrnam("efhc-build").gr_gid
    if not uid or not gid:
        raise ValueError()
    work = Path(tempfile.mkdtemp(prefix=".signed-check-", dir=WORKSPACE))
    try:
        os.chown(work, 0, gid)
        work.chmod(0o750)
        inputs, output = work / "input", work / "output"
        inputs.mkdir(mode=0o750)
        os.chown(inputs, 0, gid)
        inputs.chmod(0o750)
        output.mkdir(mode=0o700)
        os.chown(output, uid, gid)
        with archive.open("rb") as source:
            extract(source, inputs, gid, c)
        validate_inputs(inputs, c)
        command = [
            "/usr/bin/systemd-run", "--quiet", "--wait", "--pipe", "--collect",
            "--expand-environment=no", "--unit=efhc-signed-verification", "--slice=efhc-build.slice",
            "-p", "User=efhc-build", "-p", "Group=efhc-build",
            "-p", "NoNewPrivileges=yes", "-p", "ProtectSystem=strict",
            "-p", "ProtectHome=yes", "-p", "PrivateTmp=yes", "-p", "PrivateDevices=yes",
            "-p", "PrivateNetwork=yes", "-p", "CapabilityBoundingSet=",
            "-p", "RestrictSUIDSGID=yes", "-p", "ProtectKernelTunables=yes",
            "-p", "ReadWritePaths=" + str(output),
            "-p", "InaccessiblePaths=-/run/docker.sock -/var/run/docker.sock -/opt/efhc "
                  "-/var/lib/efhc-signing-enrollment -/var/lib/efhc-build-artifacts -/etc/secrets "
                  "-/var/lib/efhc-build/workspace/source -/var/lib/efhc-build/workspace/home "
                  "-/var/lib/efhc-build/workspace/artifacts",
            "-p", "RuntimeMaxSec=120", "-p", "LimitFSIZE=2G",
            "/usr/bin/python3", "-I", "-c", SANDBOX, str(inputs), str(output),
            json.dumps(c, separators=(",", ":")),
        ]
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=145, check=True,
                                env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        if result.stdout != b"VERIFIED\n":
            raise ValueError()
        receipt = {"status": "SIGNED_CANDIDATE_VERIFIED", "claim": c["claim"],
                   "signed_sha256": c["signed_sha256"], "signed_size": c["signed_size"],
                   "sfx_sha256": c["sfx_sha256"], "sfx_bytes": c["sfx_bytes"],
                   "signature_sha256": digest(inputs / (sfx + ".sig")),
                   "keyring_sha256": digest(inputs / "RELEASE-trusted.gpg"),
                   "manifest_sha256": c["manifest_sha256"],
                   "inner_zip_sha256": c["inner_zip_sha256"], "inner_zip_bytes": c["inner_zip_bytes"],
                   "fingerprint": c["fingerprint"], "extract": "PASS", "inner_verify": "PASS",
                   "source_sha": c["source_sha"], "inspect": "PASS",
                   "runtime": "NOT_RUN", "publication": "NOT_PUBLISHED"}
        if "version" in c:
            receipt.update(version=c["version"], series=c["series"])
        with (signing / "verification.json").open("x", encoding="ascii") as final:
            json.dump(receipt, final, separators=(",", ":"))
            final.write("\n")
            final.flush()
            os.fsync(final.fileno())
        return receipt
    finally:
        # Linux fd-based rmtree is symlink-attack resistant. Do not follow
        # a symlink or trust candidate-owned output during root cleanup.
        if shutil.rmtree.avoids_symlink_attacks:
            shutil.rmtree(work)


def verify_status(c):
    protected(ROOT, directory=True)
    claim = ROOT / c["claim"]
    protected(claim, directory=True)
    signing = claim / "signing"
    protected(signing, directory=True)
    archive = signing / "signed.tar.gz"
    protected(archive)
    if archive.stat().st_size != c["signed_size"] or digest(archive) != c["signed_sha256"]:
        raise ValueError()
    receipt = signing / "verification.json"
    if not receipt.exists():
        return {"status": "RECONCILE_REQUIRED" if
                (signing / "verification.started").exists() else "NOT_STARTED"}
    protected(receipt)
    if receipt.stat().st_size > 2048:
        raise ValueError()
    return json.loads(receipt.read_bytes())


def stream_signed(c, stdout):
    receipt = verify_status(c)
    expected = {"status": "SIGNED_CANDIDATE_VERIFIED", "claim": c["claim"],
                "signed_sha256": c["signed_sha256"], "signed_size": c["signed_size"],
                "sfx_sha256": c["sfx_sha256"], "sfx_bytes": c["sfx_bytes"],
                "manifest_sha256": c["manifest_sha256"], "inner_zip_sha256": c["inner_zip_sha256"],
                "inner_zip_bytes": c["inner_zip_bytes"], "fingerprint": c["fingerprint"],
                "source_sha": c["source_sha"], "extract": "PASS", "inner_verify": "PASS",
                "inspect": "PASS", "runtime": "NOT_RUN", "publication": "NOT_PUBLISHED"}
    if "version" in c:
        expected.update(version=c["version"], series=c["series"])
    if (set(receipt) != set(expected) | {"signature_sha256", "keyring_sha256"}
            or any(receipt[k] != v for k, v in expected.items())
            or any(not HEX64.fullmatch(receipt[k]) for k in ("signature_sha256", "keyring_sha256"))):
        raise ValueError()
    archive = ROOT / c["claim"] / "signing" / "signed.tar.gz"
    with os.fdopen(os.open(archive, os.O_RDONLY | os.O_NOFOLLOW), "rb") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size != c["signed_size"]):
            raise ValueError()
        remaining = c["signed_size"]
        while remaining:
            if time.time() >= c["expires_at"]:
                raise ValueError()
            chunk = source.read(min(65536, remaining))
            if not chunk:
                raise ValueError()
            stdout.write(chunk)
            remaining -= len(chunk)
        if source.read(1):
            raise ValueError()


if __name__ == "__main__":
    os.umask(0o077)
    try:
        if len(sys.argv) != 3 or sys.argv[1] not in {"verify", "status", "read-signed"} or os.geteuid() != 0:
            raise ValueError()
        c = config(sys.argv[2])
        if sys.argv[1] == "read-signed":
            stream_signed(c, sys.stdout.buffer)
        else:
            result = verify(c) if sys.argv[1] == "verify" else verify_status(c)
            print(json.dumps(result, separators=(",", ":")))
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError):
        raise SystemExit(1) from None
