"""Fixed initial setup staging; uses the pre-authorized pinned SSH path."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import selectors
import shlex
import subprocess
import tempfile
import time
from types import SimpleNamespace

from .release_setup.setup import InstallRequest, SetupCandidate
from .release_setup.setup_handoff import PinnedSetupHandoff

ROOT = "/var/lib/efhc-release-setup-v1"
SIGNED = ("/var/lib/efhc-build-artifacts/"
          "c66135ef9f63316cff117dfbb6478dbdb87ba47b14a1a99d52ce5fe2f27c91ad/"
          "signing/signed.tar.gz")
SIGNED_SHA = "75bc6e1bc13afa68409b63edaf17c7b21051b020a6cc1d2f038872969fdd6c2f"
SFX_SHA = "7cd7aa462e77aa3a3f28c805a09049f76646763e7908171574ed49a46255f406"
SOURCE = "53038e09193b8f4cd36fac9aff249863415d2e25"
FINGERPRINT = "E736775540D72A4F455D1E57C19722803B9A1687"
KEYRING_SHA = "2c3828517a3cee4ebed097a8d5d07463e63d2ef8f9fb5442699f1d7e4f7e8c30"
SIGNATURE_SHA = "838269ee929c7f7b90d70fc0780ed690ae1759b1ca76bd39e4a3829451270113"
VERIFIER_BLOB = "3efefde43ebae5adac61de99e972f02b33504e06"
TARGET = "efhc-release-vps"
AUTH = "c66135ef9f63316cff117dfbb6478dbd"
ORIGIN = "https://efhc-release-bridge.onrender.com"
META = {"target_id": TARGET, "release_sha": SOURCE,
        "artifact_sha256": SFX_SHA, "authorization_id": AUTH}
OLD_META = {**META, "authorization_id": AUTH + "b"}
PRIOR_EXPIRY = 1798693433
PRIOR_GATEWAY_SHA = "e35e759c4c289cb4bf96830c63913f6123446835e5007ac816978c3d375cc245"
LIMIT = 160000
COMMAND_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}

# Fixed gateway source; browser payload is received ONLY on stdin.
GATEWAY = r"""
import hmac, json, os, sys, time
from pathlib import Path
root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "code"))
from vps_setup import VPSSetup, SignedPreparation, protect, sync_dir, read_document
config = read_document(root / "config.json", 0)
meta = config["meta"]
bundle = root / "bundle"
signed = SignedPreparation(
    artifact=bundle / "SFX_EFHC_0001.run",
    checksum=bundle / "SFX_EFHC_0001.run.sha256",
    signature=bundle / "SFX_EFHC_0001.run.sig",
    keyring=bundle / "RELEASE-trusted.gpg",
    keyring_sha256=config["keyring_sha256"],
    fingerprint=config["fingerprint"],
    verifier=bundle / "sfx_verify.py",
    verifier_sha256=config["verifier_sha256"],
    scratch_root=root / "work",
    target_env=root / "work/input/release.env")
backend = VPSSetup(directory=root / "state", approval=root / "approval.json",
                   metadata=meta, signed=signed)
raw = sys.stdin.buffer.read(2049)
if not 1 <= len(raw) <= 2048:
    raise SystemExit(1)
from setup_handoff import decode_reply
envelope = decode_reply(raw)
redeemed = root / "owner-session.redeemed"
command = envelope.get("command")
if command == "setup_redeem":
    activation = read_document(root / "activation.json", 0)
    supplied = envelope.get("access_digest", "")
    if (set(envelope) != set(meta) | {"command", "access_digest"}
            or any(envelope[k] != v for k, v in meta.items())
            or set(activation) != {"digest", "expires_at"}
            or not isinstance(supplied, str)
            or not hmac.compare_digest(supplied, activation["digest"])
            or time.time() >= activation["expires_at"]
            or not backend.permitted() or not signed.ready(meta)
            or os.path.lexists(backend.claimdir)):
        raise SystemExit(1)
    with os.fdopen(os.open(redeemed, os.O_WRONLY | os.O_CREAT |
                           os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as out:
        out.write(b"REDEEMED\n")
        out.flush()
        os.fsync(out.fileno())
    sync_dir(root)
    print(json.dumps({**meta, "status": "REDEEMED"}, separators=(",", ":")))
else:
    if command in {"setup_claim", "setup_prepare"}:
        protect(redeemed, 0)
    sys.stdout.buffer.write(backend.dispatch(raw))
"""

# Initialization is fixed to the signed artifact, with no shell, no
# user-supplied files, and no application install. Existing partial state
# deliberately refuses replay.
INIT = r"""
import hashlib, json, os, re, stat, sys, tarfile
from pathlib import Path
root = Path(ROOT)
signed = Path(SIGNED)
def digest(path):
    with path.open("rb") as inp:
        return hashlib.file_digest(inp, "sha256").hexdigest()
def safe(path, directory=False):
    st = path.lstat()
    if (path.resolve() != path or st.st_uid != 0 or st.st_mode & 0o077
            or not (stat.S_ISDIR(st.st_mode) if directory else
                    stat.S_ISREG(st.st_mode))):
        raise ValueError("unsafe")
def put(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_EXCL |
                           os.O_CREAT | os.O_NOFOLLOW, 0o600), "wb") as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
def pure(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
payload = json.loads(sys.stdin.buffer.read(160001))
if set(payload) != {"expiry", "modules", "hashes", "gateway", "activation_digest"}:
    raise ValueError("bad payload")
if (type(payload["expiry"]) is not int
        or not re.fullmatch(r"[a-f0-9]{64}", payload["activation_digest"])
        or set(payload["modules"]) != {"setup.py", "setup_handoff.py", "vps_setup.py"}
        or set(payload["hashes"]) != set(payload["modules"])):
    raise ValueError("bad inputs")
if any(hashlib.sha256(src.encode()).hexdigest() != payload["hashes"][name]
       for name, src in payload["modules"].items()):
    raise ValueError("bad sources")
safe(signed)
if signed.stat().st_size != 11198332 or digest(signed) != SIGNED_SHA:
    raise ValueError("bad signed archive")
if os.path.lexists(root):
    safe(root, True)
    expected = {"meta": META, "fingerprint": FINGERPRINT,
                "keyring_sha256": KEYRING_SHA}
    config_path = root / "config.json"
    safe(config_path)
    config = json.loads(config_path.read_bytes())
    old_expected = {**expected, "meta": OLD_META}
    if (any(config.get(k) != v for k, v in expected.items())
            and any(config.get(k) != v for k, v in old_expected.items())):
        raise ValueError("state mismatch")
    for name, content in payload["modules"].items():
        p = root / "code" / name
        safe(p)
        if digest(p) != hashlib.sha256(content.encode()).hexdigest():
            raise ValueError("code mismatch")
    safe(root / "gateway.py")
    old_hash = digest(root / "gateway.py")
    new_hash = hashlib.sha256(payload["gateway"].encode()).hexdigest()
    safe(root / "approval.json")
    approval = json.loads((root / "approval.json").read_bytes())
    wanted_approval = {**META, "approved": True, "expires_at": payload["expiry"]}
    activation = {"digest": payload["activation_digest"],
                  "expires_at": payload["expiry"]}
    safe(root / "stage-ready")
    activated = root / "activation.json"
    if old_hash == new_hash and activated.is_file():
        safe(activated)
        if (config.get("meta") != META or approval != wanted_approval
                or json.loads(activated.read_bytes()) != activation):
            raise ValueError("activation mismatch")
    else:
        if (old_hash != PRIOR_GATEWAY_SHA or os.path.lexists(activated)
                or approval != {**config["meta"], "approved": True,
                                "expires_at": PRIOR_EXPIRY}
                or os.path.lexists(root / "owner-session.redeemed")
                or os.path.lexists(root / "state/claim")
                or os.path.lexists(root / "activation-rotated")):
            raise ValueError("activation rotation refused")
        # No artifact/code modules or app state are changed; gateway is
        # replaced only from the exact previous fixed source, to deny the
        # former activation protocol. All writes are metadata-only.
        for name, data in (
            (".config-rotate", pure({**config, "meta": META})),
            (".approval-rotate", pure(wanted_approval)),
            (".gateway-rotate", payload["gateway"].encode()),
            (".activation-rotate", pure(activation)),
        ):
            put(root / name, data)
        os.replace(root / ".gateway-rotate", root / "gateway.py")
        os.replace(root / ".config-rotate", root / "config.json")
        os.replace(root / ".approval-rotate", root / "approval.json")
        os.replace(root / ".activation-rotate", activated)
        put(root / "activation-rotated", b"ROTATED\n")
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    print("SETUP_STAGED")
    raise SystemExit(0)
root.mkdir(mode=0o700)
for name in ("code", "bundle", "state", "work"):
    (root / name).mkdir(mode=0o700)
(root / "work/input").mkdir(mode=0o700)
all_names = {"SFX_EFHC_0001.run", "SFX_EFHC_0001.run.sha256",
             "SFX_EFHC_0001.run.sig", "RELEASE-trusted.gpg",
             "RELEASE-fingerprint.txt", "SIGNING_EVIDENCE.json",
             "SFX_MANIFEST.json", "EFHC_Bot_v1_0_0.zip.sha256",
             "PACKAGING_EVIDENCE.json", "SOURCE_PROVENANCE.json", "sfx_verify.py"}
wanted = {"SFX_EFHC_0001.run", "SFX_EFHC_0001.run.sha256",
          "SFX_EFHC_0001.run.sig", "RELEASE-trusted.gpg", "sfx_verify.py"}
seen = set()
with tarfile.open(signed, "r:gz") as archive:
    for member in archive:
        if (member.name not in all_names or member.name in seen
                or not member.isreg() or not 0 < member.size <= 12000000):
            raise ValueError("archive member")
        seen.add(member.name)
        if member.name not in wanted:
            continue
        data = archive.extractfile(member).read(member.size + 1)
        if len(data) != member.size:
            raise ValueError("truncated")
        put(root / "bundle" / member.name, data)
if seen != all_names:
    raise ValueError("archive inventory")
bundle = root / "bundle"
run = bundle / "SFX_EFHC_0001.run"
if (run.stat().st_size != 11354505 or digest(run) != SFX_SHA
        or digest(bundle / "SFX_EFHC_0001.run.sig") != SIGNATURE_SHA
        or digest(bundle / "RELEASE-trusted.gpg") != KEYRING_SHA
        or (bundle / "SFX_EFHC_0001.run.sha256").read_bytes() !=
        (SFX_SHA + "  SFX_EFHC_0001.run\n").encode()):
    raise ValueError("signed input mismatch")
verify = (bundle / "sfx_verify.py").read_bytes()
if hashlib.sha1(("blob %d\0" % len(verify)).encode() + verify).hexdigest() != VERIFIER_BLOB:
    raise ValueError("verifier mismatch")
for name, content in payload["modules"].items():
    put(root / "code" / name, content.encode())
put(root / "gateway.py", payload["gateway"].encode())
put(root / "config.json", pure({"meta": META, "fingerprint": FINGERPRINT,
                               "keyring_sha256": KEYRING_SHA,
                               "verifier_sha256": hashlib.sha256(verify).hexdigest()}))
put(root / "approval.json", pure({**META, "approved": True,
                                 "expires_at": payload["expiry"]}))
put(root / "activation.json", pure({"digest": payload["activation_digest"],
                                   "expires_at": payload["expiry"]}))
put(root / "stage-ready", b"READY\n")
for p in (root / "bundle", root / "code", root / "work/input", root / "work",
          root / "state", root, root.parent):
    fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
print("SETUP_STAGED")
"""


def init_command():
    pins = {name: globals()[name] for name in (
        "ROOT", "SIGNED", "SIGNED_SHA", "SFX_SHA", "SIGNATURE_SHA",
        "KEYRING_SHA", "FINGERPRINT", "VERIFIER_BLOB", "META", "OLD_META",
        "PRIOR_EXPIRY", "PRIOR_GATEWAY_SHA")}
    script = "\n".join(f"{k}={v!r}" for k, v in pins.items()) + "\n" + INIT
    return "/usr/bin/python3 -I -B -c " + shlex.quote(script)


def gateway_command():
    return "/usr/bin/python3 -I -B " + ROOT + "/gateway.py"


def bounded(argv, payload, timeout):
    if len(payload) > LIMIT:
        raise ValueError("limit")
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, close_fds=True,
                            env=COMMAND_ENV)
    try:
        assert proc.stdin is not None and proc.stdout is not None
        deadline = time.monotonic() + timeout
        output = bytearray()
        written = 0
        os.set_blocking(proc.stdin.fileno(), False)
        os.set_blocking(proc.stdout.fileno(), False)
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdin, selectors.EVENT_WRITE)
            selector.register(proc.stdout, selectors.EVENT_READ)
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not (events := selector.select(remaining)):
                    raise ValueError("timeout")
                for key, _ in events:
                    if key.fileobj is proc.stdin:
                        written += os.write(proc.stdin.fileno(),
                                            payload[written:written + 8192])
                        if written == len(payload):
                            selector.unregister(proc.stdin)
                            proc.stdin.close()
                    else:
                        data = os.read(proc.stdout.fileno(), 4097 - len(output))
                        if not data:
                            selector.unregister(proc.stdout)
                        else:
                            output.extend(data)
                            if len(output) > 4096:
                                raise ValueError("output limit")
        if proc.wait(timeout=max(0.001, deadline - time.monotonic())):
            raise ValueError("unavailable")
        return bytes(output)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        if proc.stdin is not None:
            proc.stdin.close()
        if proc.stdout is not None:
            proc.stdout.close()


class Bootstrap:
    def __init__(self, control, expected, host, pin):
        if not control.match(control.FINGERPRINT, expected) or not control.match(
                control.FINGERPRINT, pin):
            raise ValueError("invalid pin")
        self.control = control
        self.expected = expected
        self.host = str(ipaddress.ip_address(host))
        self.pin = pin
        self.target_id = TARGET

    def call(self, command, payload, timeout=180):
        control = self.control
        with control.verified_bootstrap_identity(self.expected) as identity:
            scanned = control.scan_host_key(self.host)
            if scanned is None or scanned[0] != self.pin:
                raise ValueError("host pin mismatch")
            with tempfile.NamedTemporaryFile(mode="w+b") as known:
                os.fchmod(known.fileno(), 0o600)
                known.write(self.host.encode("ascii") + b" " + scanned[1])
                known.flush()
                argv = control.bootstrap_ssh_argv(self.host, identity, known.name)
                argv[-1] = command
                return bounded(argv, payload, timeout)

    def stage(self, expiry, digest):
        directory = Path(__file__).resolve().parent / "release_setup"
        modules = {name: (directory / name).read_text("utf-8") for name in (
            "setup.py", "setup_handoff.py", "vps_setup.py")}
        payload = json.dumps({"expiry": expiry, "activation_digest": digest,
                              "modules": modules,
                              "hashes": {k: hashlib.sha256(v.encode()).hexdigest()
                                         for k, v in modules.items()},
                              "gateway": GATEWAY}, ensure_ascii=True,
                             separators=(",", ":")).encode()
        if self.call(init_command(), payload) != b"SETUP_STAGED\n":
            raise ValueError("stage unavailable")

    def transport(self, _config, envelope):
        return self.call(gateway_command(), json.dumps(
            envelope, separators=(",", ":"), ensure_ascii=True).encode())

    def redeem(self):
        result = json.loads(self.transport(None, {"command": "setup_redeem",
                                                 **META, "access_digest": self.activation_digest}))
        return result == {**META, "status": "REDEEMED"}


def initialize(control, expiry, digest):
    if (not re.fullmatch(r"[a-f0-9]{64}", digest)
            or not 0 < expiry - time.time() <= 5500):
        raise ValueError("invalid setup window")
    transport = Bootstrap(control,
        os.environ["BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT"],
        os.environ["BRIDGE_SSH_HOST"],
        os.environ["BRIDGE_BOOTSTRAP_HOST_FINGERPRINT"])
    transport.activation_digest = digest
    if os.environ.get("BRIDGE_SETUP_REQUIRE_ACTIVE_UNUSED") == "1":
        payload = json.dumps({**renewal_pins(),
                              "prior": {"digest": digest, "expires_at": expiry}},
                             separators=(",", ":")).encode()
        status = transport.call(renewal_command(RENEW_STATUS), payload,
                                60).decode("ascii").strip()
        if status != "NOT_EXPIRED":
            safe = status if re.fullmatch(r"[A-Z_]{1,80}", status) else "STATE_UNKNOWN"
            print("BRIDGE_SETUP_ACTIVE_UNUSED_REFUSED " + safe, flush=True)
            raise ValueError("active setup not unused")
        print("BRIDGE_SETUP_ACTIVE_UNUSED_PASS", flush=True)
    elif os.environ.get("BRIDGE_SETUP_PRIOR_CODE_SHA256"):
        payload = json.dumps({**renewal_pins(), "prior": prior_activation(),
                              "next": {"digest": digest, "expires_at": expiry}},
                             separators=(",", ":")).encode()
        if transport.call(renewal_command(RENEW), payload, 60) != b"SETUP_RENEWED\n":
            raise ValueError("renewal unavailable")
    else:
        transport.stage(expiry, digest)
    request = InstallRequest(SFX_SHA, AUTH)
    handoff = PinnedSetupHandoff(transport, transport.transport,
                                 SOURCE, request)
    if not handoff.readiness(request):
        raise ValueError("signed setup unavailable")
    app = SetupCandidate.from_public_tree(origin=ORIGIN,
        access_code_digest=digest, request=request,
        readiness=handoff.readiness, gate=handoff.gate,
        handoff=handoff.handoff, redeem=transport.redeem)
    app.valid_until = time.monotonic() + max(0, expiry - time.time())
    return app


# Expired-code renewal is not artifact staging. It may only replace the
# two existing authorization metadata files after an exact state match.
RENEW = r"""
import hashlib, json, os, re, stat, sys, time
from pathlib import Path
root = Path(ROOT)
signed = Path(SIGNED)
def digest(path):
    with path.open("rb") as inp:
        return hashlib.file_digest(inp, "sha256").hexdigest()
def safe(path, directory=False):
    st = path.lstat()
    if (path.resolve() != path or st.st_uid != 0 or st.st_mode & 0o077
            or not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode))):
        raise ValueError("unsafe")
def read(path):
    safe(path)
    if path.stat().st_size > 2048:
        raise ValueError("metadata bound")
    return json.loads(path.read_bytes())
def put(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT |
                           os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as out:
        out.write(json.dumps(data, sort_keys=True, separators=(",", ":")).encode())
        out.flush()
        os.fsync(out.fileno())
p = json.loads(sys.stdin.buffer.read(8193))
if set(p) != {"prior", "next", "hashes", "gateway_sha"}:
    raise ValueError("invalid renewal")
for key in ("prior", "next"):
    a = p[key]
    if (set(a) != {"digest", "expires_at"}
            or type(a["expires_at"]) is not int
            or not re.fullmatch(r"[a-f0-9]{64}", a["digest"])):
        raise ValueError("invalid activation")
if (set(p["hashes"]) != {"setup.py", "setup_handoff.py", "vps_setup.py"}
        or not re.fullmatch(r"[a-f0-9]{64}", p["gateway_sha"])):
    raise ValueError("invalid code pins")
safe(root, True)
safe(signed)
safe(root / "stage-ready")
if signed.stat().st_size != 11198332 or digest(signed) != SIGNED_SHA:
    raise ValueError("signed archive changed")
config = read(root / "config.json")
if (config.get("meta") != META or config.get("fingerprint") != FINGERPRINT
        or config.get("keyring_sha256") != KEYRING_SHA):
    raise ValueError("configuration changed")
for name, expected in p["hashes"].items():
    path = root / "code" / name
    safe(path)
    if digest(path) != expected:
        raise ValueError("code changed")
safe(root / "gateway.py")
if digest(root / "gateway.py") != p["gateway_sha"]:
    raise ValueError("gateway changed")
activated = root / "activation.json"
actual = read(activated)
approval = read(root / "approval.json")
wanted = {**META, "approved": True, "expires_at": p["next"]["expires_at"]}
if actual == p["next"] and approval == wanted:
    print("SETUP_RENEWED")
    raise SystemExit(0)
marker = root / ("activation-renewed-" + p["prior"]["digest"][:12])
if (actual != p["prior"]
        or approval != {**META, "approved": True,
                        "expires_at": p["prior"]["expires_at"]}
        or time.time() < p["prior"]["expires_at"]
        or not 0 < p["next"]["expires_at"] - time.time() <= 5600
        or p["next"]["digest"] == p["prior"]["digest"]
        or os.path.lexists(root / "owner-session.redeemed")
        or os.path.lexists(root / "state/claim")
        or os.path.lexists(root / "work/input/release.env")
        or os.path.lexists(Path("/opt/efhc/current"))
        or os.path.lexists(marker)
        or os.path.lexists(root / ".approval-renew")
        or os.path.lexists(root / ".activation-renew")):
    raise ValueError("expired unused activation required")
put(root / ".approval-renew", wanted)
put(root / ".activation-renew", p["next"])
os.replace(root / ".approval-renew", root / "approval.json")
os.replace(root / ".activation-renew", activated)
put(marker, {"renewed": True})
fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
try:
    os.fsync(fd)
finally:
    os.close(fd)
print("SETUP_RENEWED")
"""

RENEW_STATUS = r"""
import hashlib, json, os, stat, sys, time
from pathlib import Path
root = Path(ROOT)
signed = Path(SIGNED)
def digest(path):
    with path.open("rb") as inp:
        return hashlib.file_digest(inp, "sha256").hexdigest()
def safe(path, directory=False):
    st = path.lstat()
    if (path.resolve() != path or st.st_uid != 0 or st.st_mode & 0o077
            or not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode))):
        raise ValueError("unsafe")
def read(path):
    safe(path)
    if path.stat().st_size > 2048:
        raise ValueError("metadata bound")
    return json.loads(path.read_bytes())
def status():
    p = json.loads(sys.stdin.buffer.read(8193))
    if set(p) != {"prior", "hashes", "gateway_sha"}:
        return "STATE_UNKNOWN"
    safe(root, True)
    safe(signed)
    safe(root / "stage-ready")
    if signed.stat().st_size != 11198332 or digest(signed) != SIGNED_SHA:
        return "SIGNED_ARCHIVE_MISMATCH"
    config = read(root / "config.json")
    if (config.get("meta") != META or config.get("fingerprint") != FINGERPRINT
            or config.get("keyring_sha256") != KEYRING_SHA):
        return "STATE_UNKNOWN"
    if set(p["hashes"]) != {"setup.py", "setup_handoff.py", "vps_setup.py"}:
        return "STATE_UNKNOWN"
    for name, expected in p["hashes"].items():
        path = root / "code" / name
        safe(path)
        if digest(path) != expected:
            return "STAGED_CODE_MISMATCH"
    safe(root / "gateway.py")
    if digest(root / "gateway.py") != p["gateway_sha"]:
        return "GATEWAY_MISMATCH"
    if os.path.lexists(Path("/opt/efhc/current")):
        return "RELEASE_CURRENT_PRESENT"
    if os.path.lexists(root / "state/claim"):
        claim = read(root / "state/claim/state.json")
        allowed = {"CLAIMED", "PREPARING", "PREPARED", "RECONCILE_REQUIRED"}
        state = claim.get("status")
        return "CLAIM_" + state if state in allowed else "CLAIM_UNKNOWN"
    if os.path.lexists(root / "work/input/release.env"):
        return "ENV_PRESENT"
    if os.path.lexists(root / "owner-session.redeemed"):
        return "SESSION_REDEEMED"
    activated = read(root / "activation.json")
    approval = read(root / "approval.json")
    if (activated != p["prior"]
            or approval != {**META, "approved": True,
                            "expires_at": p["prior"]["expires_at"]}):
        return "ACTIVATION_MISMATCH"
    if time.time() < p["prior"]["expires_at"]:
        return "NOT_EXPIRED"
    if (os.path.lexists(root / ".approval-renew")
            or os.path.lexists(root / ".activation-renew")
            or os.path.lexists(root / ("activation-renewed-" + p["prior"]["digest"][:12]))):
        return "RENEWAL_UNCERTAIN"
    return "EXPIRED_UNUSED_READY"
try:
    print(status())
except Exception:
    print("STATE_UNKNOWN")
"""


def prior_activation():
    digest = os.environ["BRIDGE_SETUP_PRIOR_CODE_SHA256"]
    expiry = int(os.environ["BRIDGE_SETUP_PRIOR_EXPIRES_AT"])
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("invalid prior activation")
    return {"digest": digest, "expires_at": expiry}


def renewal_command(source):
    pins = {name: globals()[name] for name in (
        "ROOT", "SIGNED", "SIGNED_SHA", "FINGERPRINT", "KEYRING_SHA", "META")}
    script = "\n".join(f"{k}={v!r}" for k, v in pins.items()) + "\n" + source
    return "/usr/bin/python3 -I -B -c " + shlex.quote(script)


def renewal_pins():
    directory = Path(__file__).resolve().parent / "release_setup"
    return {"hashes": {name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
                      for name in ("setup.py", "setup_handoff.py", "vps_setup.py")},
            "gateway_sha": hashlib.sha256(GATEWAY.encode()).hexdigest()}


def renewal_status(control):
    transport = Bootstrap(control,
        os.environ["BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT"],
        os.environ["BRIDGE_SSH_HOST"],
        os.environ["BRIDGE_BOOTSTRAP_HOST_FINGERPRINT"])
    payload = json.dumps({**renewal_pins(), "prior": prior_activation()},
                         separators=(",", ":")).encode()
    try:
        return transport.call(renewal_command(RENEW_STATUS), payload,
                              60).decode("ascii").strip()
    except Exception:
        return "STATE_TRANSPORT_UNAVAILABLE"


def stage_status(control):
    transport = Bootstrap(control,
        os.environ["BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT"],
        os.environ["BRIDGE_SSH_HOST"],
        os.environ["BRIDGE_BOOTSTRAP_HOST_FINGERPRINT"])
    script = ("ROOT=" + repr(ROOT) + "\nSIGNED=" + repr(SIGNED)
              + "\nSIGNED_SHA=" + repr(SIGNED_SHA) + "\n" + r"""
from pathlib import Path
import hashlib, json, os, stat, sys
root = Path(ROOT)
signed = Path(SIGNED)
def check(path):
    st = path.lstat()
    return st.st_uid == 0 and not st.st_mode & 0o077 and path.resolve() == path
if not signed.is_file():
    print("ARTIFACT_ABSENT")
    raise SystemExit(0)
if not check(signed):
    print("ARTIFACT_PERMISSIONS")
    raise SystemExit(0)
with signed.open("rb") as stream:
    if hashlib.file_digest(stream, "sha256").hexdigest() != SIGNED_SHA:
        print("ARTIFACT_HASH_MISMATCH")
        raise SystemExit(0)
if not os.path.lexists(root):
    print("STAGE_ABSENT")
    raise SystemExit(0)
if not check(root) or not root.is_dir():
    print("STAGE_PERMISSIONS")
    raise SystemExit(0)
if not (root / "stage-ready").is_file():
    print("STAGE_PARTIAL")
    raise SystemExit(0)
sys.path.insert(0, str(root / "code"))
try:
    import vps_setup
    config = vps_setup.read_document(root / "config.json", 0)
    b = root / "bundle"
    signed = vps_setup.SignedPreparation(
        artifact=b / "SFX_EFHC_0001.run",
        checksum=b / "SFX_EFHC_0001.run.sha256",
        signature=b / "SFX_EFHC_0001.run.sig",
        keyring=b / "RELEASE-trusted.gpg",
        keyring_sha256=config["keyring_sha256"],
        fingerprint=config["fingerprint"],
        verifier=b / "sfx_verify.py",
        verifier_sha256=config["verifier_sha256"],
        scratch_root=root / "work", target_env=root / "work/input/release.env")
    approval=vps_setup.read_document(root / "approval.json", 0)
    print("STAGE_READY" if signed.ready(config["meta"]) else "STAGE_NOT_READY")
except Exception as exc:
    allowed = {"UNSAFE_PATH", "UNSAFE_TARGET", "INVALID_STATE",
               "TRUST_PIN_MISMATCH", "ARTIFACT_PIN_MISMATCH",
               "PACKAGE_INVALID", "SOURCE_PIN_MISMATCH", "VERIFIER_MISMATCH"}
    code = str(exc)
    if type(exc).__name__ == "Unavailable" and code in allowed:
        print("STAGE_" + code)
    elif type(exc).__name__ in {"CalledProcessError", "TimeoutExpired", "ValueError",
                               "FileNotFoundError", "TypeError", "AttributeError"}:
        print("STAGE_ERROR_" + type(exc).__name__.upper())
    else:
        print("STAGE_OTHER")
""")
    try:
        return transport.call("/usr/bin/python3 -I -B -c " +
                              shlex.quote(script), b"", 180).decode("ascii").strip()
    except Exception:
        return "STAGE_TRANSPORT_UNAVAILABLE"

# Owner-requested read-only reconciliation. Never read release.env, keys,
# request bodies, or application data. Only validated operation metadata
# and existence/permission checks may cross the fixed pinned SSH channel.
CLAIM_STATUS = r"""
import json, os, re, stat
from pathlib import Path
root = Path(ROOT)
def safe(path, directory=False):
    st = path.lstat()
    return (path.resolve() == path and st.st_uid == 0
            and not st.st_mode & 0o077
            and (stat.S_ISDIR(st.st_mode) if directory else
                 stat.S_ISREG(st.st_mode)))
def read_metadata(path):
    if not safe(path) or path.stat().st_size > 2048:
        raise ValueError("unsafe metadata")
    return json.loads(path.read_bytes())
def status():
    if not safe(root, True) or not safe(root / "state", True):
        raise ValueError("unsafe stage")
    if not safe(root / "stage-ready"):
        raise ValueError("stage incomplete")
    claim = root / "state/claim"
    staged_env = root / "work/input/release.env"
    present = os.path.lexists(staged_env)
    secure = False
    if present:
        # Metadata only: do not open/read the file, even if valid.
        secure = safe(staged_env) and stat.S_IMODE(staged_env.lstat().st_mode) == 0o600
    redeemed = os.path.lexists(root / "owner-session.redeemed")
    current = os.path.lexists(Path("/opt/efhc/current"))
    reply = {"status": "SESSION_REDEEMED" if redeemed else "NO_CLAIM",
             "env_present": present, "env_secure": secure,
             "release_current": current, "redeemed": redeemed}
    if os.path.lexists(claim):
        if not safe(claim, True):
            raise ValueError("unsafe claim")
        state = read_metadata(claim / "state.json")
        if (set(state) != set(META) | {"status", "operation_id"}
                or any(state[k] != v for k, v in META.items())
                or not isinstance(state["operation_id"], str)
                or not re.fullmatch(r"[a-f0-9]{32}", state["operation_id"])
                or state["status"] not in {"CLAIMED", "PREPARING",
                                           "PREPARED", "RECONCILE_REQUIRED"}):
            raise ValueError("invalid claim")
        reply.update(status=state["status"], operation_id=state["operation_id"])
    return reply
try:
    print(json.dumps(status(), separators=(",", ":")))
except Exception:
    print('{"status":"UNKNOWN"}')
"""


def claim_status(control):
    transport = Bootstrap(control,
        os.environ["BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT"],
        os.environ["BRIDGE_SSH_HOST"],
        os.environ["BRIDGE_BOOTSTRAP_HOST_FINGERPRINT"])
    try:
        raw = transport.call(renewal_command(CLAIM_STATUS), b"", 30)
        data = json.loads(raw)
        if data == {"status": "UNKNOWN"}:
            return data
        state = data.get("status")
        flags = {"env_present", "env_secure", "release_current", "redeemed"}
        base = {"status"} | flags
        if state in {"CLAIMED", "PREPARING", "PREPARED", "RECONCILE_REQUIRED"}:
            if (set(data) != base | {"operation_id"}
                    or not re.fullmatch(r"[a-f0-9]{32}", data["operation_id"])):
                raise ValueError("invalid claim answer")
        elif state not in {"SESSION_REDEEMED", "NO_CLAIM"} or set(data) != base:
            raise ValueError("invalid status answer")
        if any(type(data[key]) is not bool for key in flags):
            raise ValueError("invalid flags")
        return data
    except Exception:
        return {"status": "UNKNOWN"}
