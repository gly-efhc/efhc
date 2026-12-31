"""VPS-local fixed setup actions; not registered or started by this file."""
import contextlib
import fcntl
import hashlib
import types
import json
import os
from pathlib import Path
import secrets
import stat
import subprocess
import tempfile
import time

try:
    from .setup import input_shape
    from .setup_handoff import decode_reply, ID, SHA, DIGEST, TARGET
except ImportError:
    from setup import input_shape
    from setup_handoff import decode_reply, ID, SHA, DIGEST, TARGET

ENV = {
    "PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C",
    "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
}
MAX_DOCUMENT = 2048
ACTIONS = {
    "setup_readiness", "setup_claim", "setup_prepare", "setup_status"
}
META = {"target_id", "release_sha", "artifact_sha256", "authorization_id"}


class Unavailable(RuntimeError):
    """A fixed status, without values, traceback, subprocess stderr."""


def protect(path, uid, directory=False):
    path = Path(path)
    info = path.lstat()
    if (not path.is_absolute() or path.resolve() != path
            or info.st_uid != uid or info.st_mode & 0o077
            or not (stat.S_ISDIR(info.st_mode) if directory
                    else stat.S_ISREG(info.st_mode))):
        raise Unavailable("UNSAFE_PATH")
    return path


def read_document(path, uid):
    path = protect(path, uid)
    with path.open("rb") as stream:
        data = stream.read(MAX_DOCUMENT + 1)
    if len(data) > MAX_DOCUMENT:
        raise Unavailable("INVALID_STATE")
    return decode_reply(data)


def write_document(directory, name, data):
    fd, temp = tempfile.mkstemp(prefix=".state-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            json.dump(data, stream, sort_keys=True, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, directory / name)
        sync_dir(directory)
    finally:
        if os.path.lexists(temp):
            os.unlink(temp)


def sync_dir(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


# This tiny fixed adapter is not the canonical implementation: it imports
# that implementation only after the authenticated package is extracted.
# Input is stdin only, with no values in argv, env, stdout or stderr.
WORKER = """
import json, sys
from pathlib import Path
from urllib.request import ProxyHandler, build_opener
release = Path(sys.argv[1])
target = Path(sys.argv[2])
sys.path.insert(0, str(release / 'scripts/release'))
import prepare_env as canonical
values = json.loads(sys.stdin.buffer.read(2049))
if set(values) != {'domain', 'telegram', 'ton'}:
    raise SystemExit(1)
opener = build_opener(ProxyHandler({}), canonical.NoRedirect())
owner = canonical.resolve_owner_bindings(
    values['domain'], values['telegram'], values['ton'], opener)
if owner['BOT_USERNAME'].casefold() != 'efhc_bot':
    raise SystemExit(1)
canonical.prepare_environment(release / '.env.example', target, owner)
"""


class SignedPreparation:
    """Concrete VPS preparation only; never invokes SFX apply.

    All paths/identity pins below are installed out of band by OWNER.
    An independently verified sfx_verify.py is required.
    """

    def __init__(self, *, artifact, checksum, signature, keyring,
                 keyring_sha256, fingerprint, verifier, verifier_sha256,
                 scratch_root, target_env, uid=0):
        self.uid = uid
        self.artifact, self.checksum = Path(artifact), Path(checksum)
        self.signature, self.keyring = Path(signature), Path(keyring)
        self.keyring_sha256 = keyring_sha256
        self.fingerprint = fingerprint
        self.verifier = Path(verifier)
        self.verifier_sha256 = verifier_sha256
        self.scratch_root = protect(scratch_root, uid, directory=True)
        self.target = Path(target_env)
        protect(self.target.parent, uid, directory=True)
        if (self.target != self.scratch_root / "input" / "release.env"
                or Path("/opt/efhc") in self.target.parents):
            raise Unavailable("UNSAFE_TARGET")

    @contextlib.contextmanager
    def authenticated(self, meta):
        for path in (self.artifact, self.checksum, self.signature,
                     self.keyring, self.verifier):
            protect(path, self.uid)
        if (sha256(self.keyring) != self.keyring_sha256
                or sha256(self.verifier) != self.verifier_sha256):
            raise Unavailable("TRUST_PIN_MISMATCH")
        with tempfile.TemporaryDirectory(dir=self.scratch_root,
                                         prefix="setup-auth-") as name:
            work = Path(name)
            # Compile the exact digest-verified bytes, not a file reopened
            # between the integrity check and execution.
            code = self.verifier.read_bytes()
            if (len(code) > 1024 * 1024
                    or hashlib.sha256(code).hexdigest() !=
                    self.verifier_sha256):
                raise Unavailable("TRUST_PIN_MISMATCH")
            verifier = types.ModuleType("efhc_trusted_sfx_verify")
            verifier.__file__ = str(self.verifier)
            with open(os.devnull, "w") as quiet:
                with contextlib.redirect_stdout(quiet), \
                        contextlib.redirect_stderr(quiet):
                    exec(compile(code, str(self.verifier), 'exec'),
                         verifier.__dict__)
                    candidate = verifier.authenticate(
                        work, self.artifact, self.checksum, self.signature,
                        self.keyring, self.fingerprint)
            if (sha256(work / "trusted.gpg") != self.keyring_sha256
                    or sha256(candidate) != meta["artifact_sha256"]):
                raise Unavailable("ARTIFACT_PIN_MISMATCH")
            yield work, candidate

    def ready(self, meta):
        if os.path.lexists(self.target):
            return False
        with self.verified_release(meta):
            return True

    def run(self, argv, payload=None, timeout=120):
        # No shell interpolation. stdout/stderr contain no usable evidence.
        subprocess.run(argv, input=b"" if payload is None else payload,
                       stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True,
                       env=ENV, timeout=timeout, close_fds=True)

    @contextlib.contextmanager
    def verified_release(self, meta):
        with self.authenticated(meta) as (work, candidate):
            stage = work / "stage"
            release = work / "release"
            self.run(["/bin/bash", str(candidate), "--check"])
            # Authenticated archive extraction only, never startup/apply.
            self.run(["/bin/bash", str(candidate), "--noexec",
                      "--target", str(stage)])
            packages = list(stage.glob("EFHC_Bot_v*.zip"))
            if len(packages) != 1:
                raise Unavailable("PACKAGE_INVALID")
            package = packages[0]
            checksum = Path(str(package) + ".sha256")
            self.run(["/usr/bin/python3", "-B", "-s",
                      str(stage / "sfx_manifest.py"), "verify",
                      str(package), str(checksum),
                      str(stage / "SFX_MANIFEST.json")])
            self.run(["/usr/bin/python3", "-B", "-s",
                      str(stage / "release_package.py"), "verify",
                      str(package), str(checksum), "--extract", str(release)])
            with (release / "RELEASE_METADATA.json").open("rb") as stream:
                metadata = decode_reply(stream.read(MAX_DOCUMENT + 1))
            if metadata.get("source_commit") != meta["release_sha"]:
                raise Unavailable("SOURCE_PIN_MISMATCH")
            for file in ("release_package.py", "sfx_manifest.py"):
                if sha256(stage / file) != sha256(
                        release / "scripts/release" / file):
                    raise Unavailable("VERIFIER_MISMATCH")
            yield release

    def prepare(self, meta, values):
        if os.path.lexists(self.target) or not input_shape(values):
            raise Unavailable("PREPARATION_REFUSED")
        with self.verified_release(meta) as release:
            payload = json.dumps(values, separators=(",", ":")).encode()
            try:
                self.run(["/usr/bin/python3", "-I", "-B", "-c", WORKER,
                          str(release), str(self.target)], payload, 120)
            finally:
                del payload
            protect(self.target, self.uid)
        return "PREPARED"


class VPSSetup:
    """Dispatch only installed fixed actions, with a durable one-shot claim."""

    def __init__(self, *, directory, approval, metadata, signed, uid=0,
                 now=time.time):
        self.directory = protect(directory, uid, directory=True)
        self.approval = Path(approval)
        self.metadata = dict(metadata)
        self.signed = signed
        self.uid = uid
        self.now = now
        if (set(metadata) != META
                or not TARGET.fullmatch(metadata["target_id"])
                or not SHA.fullmatch(metadata["release_sha"])
                or not DIGEST.fullmatch(metadata["artifact_sha256"])
                or not ID.fullmatch(metadata["authorization_id"])):
            raise Unavailable("INVALID_CONFIG")
        self.claimdir = self.directory / "claim"

    def permitted(self):
        approval = read_document(self.approval, self.uid)
        return (set(approval) == META | {"expires_at", "approved"}
                and all(approval[k] == self.metadata[k] for k in META)
                and approval["approved"] is True
                and type(approval["expires_at"]) is int
                and self.now() < approval["expires_at"])

    def claim_state(self):
        protect(self.claimdir, self.uid, directory=True)
        state = read_document(self.claimdir / "state.json", self.uid)
        if (set(state) != META | {"status", "operation_id"}
                or any(state[k] != self.metadata[k] for k in META)
                or not isinstance(state["operation_id"], str)
                or not ID.fullmatch(state["operation_id"])
                or state["status"] not in {"CLAIMED", "PREPARING",
                                           "PREPARED", "RECONCILE_REQUIRED"}):
            raise Unavailable("INVALID_STATE")
        return state

    def reply(self, status, operation=None):
        result = {**self.metadata, "status": status}
        if operation is not None:
            result["operation_id"] = operation
        return result

    def handle(self, envelope):
        """Called only by the separately authorized installed SSH gateway."""
        command = envelope.get("command")
        if command not in ACTIONS:
            raise Unavailable("INVALID_ACTION")
        extra = {"operation_id"} if command in {
            "setup_prepare", "setup_status"} else set()
        if command == "setup_prepare":
            extra |= {"domain", "telegram", "ton"}
        if (set(envelope) != META | {"command"} | extra
                or any(envelope[k] != self.metadata[k] for k in META)):
            raise Unavailable("INVALID_REQUEST")
        operation = envelope.get("operation_id")
        if operation is not None and (not isinstance(operation, str)
                                      or not ID.fullmatch(operation)):
            raise Unavailable("INVALID_REQUEST")
        # Status is a read-only query on the same operation, even when the
        # approved mutation window has expired.
        if command == "setup_status":
            state = self.claim_state()
            if operation != state["operation_id"]:
                raise Unavailable("INVALID_OPERATION")
            return state
        if not self.permitted():
            raise Unavailable("OWNER_APPROVAL_REQUIRED")
        if command in {"setup_readiness", "setup_claim"}:
            if os.path.lexists(self.claimdir) or not self.signed.ready(
                    self.metadata):
                raise Unavailable("NOT_READY")
            if command == "setup_readiness":
                return self.reply("READY")
            # Exclusive durable claim; crash after mkdir refuses replay.
            self.claimdir.mkdir(mode=0o700)
            sync_dir(self.directory)
            operation = secrets.token_hex(16)
            state = self.reply("CLAIMED", operation)
            write_document(self.claimdir, "state.json", state)
            return state
        protect(self.claimdir, self.uid, directory=True)
        lockfd = os.open(self.claimdir / "lock",
                         os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
        try:
            fcntl.flock(lockfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            state = self.claim_state()
            if (operation != state["operation_id"]
                    or state["status"] != "CLAIMED"):
                raise Unavailable("RECONCILE_REQUIRED")
            values = {k: envelope[k] for k in ("domain", "telegram", "ton")}
            write_document(self.claimdir, "state.json",
                           self.reply("PREPARING", operation))
            try:
                if (not all(type(v) is str for v in values.values())
                        or not input_shape(values)):
                    raise Unavailable("INVALID_INPUT")
                if self.signed.prepare(self.metadata, values) != "PREPARED":
                    raise Unavailable("PREPARATION_FAILED")
                state = self.reply("PREPARED", operation)
                write_document(self.claimdir, "state.json", state)
                return state
            except Exception:
                write_document(self.claimdir, "state.json",
                               self.reply("RECONCILE_REQUIRED", operation))
                raise Unavailable("RECONCILE_REQUIRED") from None
            finally:
                values.clear()
        finally:
            os.close(lockfd)

    def dispatch(self, raw):
        """Fixed bounded stdin to generic bounded stdout for gateway routing."""
        try:
            if not isinstance(raw, bytes) or len(raw) > MAX_DOCUMENT:
                raise Unavailable("INVALID_REQUEST")
            envelope = decode_reply(raw)
            try:
                state = self.handle(envelope)
                return json.dumps(state, separators=(",", ":")).encode()
            finally:
                envelope.clear()
        except Exception:
            return b'{"status":"RECONCILE_REQUIRED"}'
