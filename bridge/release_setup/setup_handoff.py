"""Narrow setup protocol over the existing pinned Bridge SSH stdin."""
import json
import re

try:
    from .setup import InstallClaim, InstallRequest
except ImportError:
    from setup import InstallClaim, InstallRequest

MAX_REPLY = 4096
TARGET = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"[a-f0-9]{32}")


class SetupUnavailable(RuntimeError):
    """Never carries transport exception details or request content."""


def pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


def decode_reply(raw):
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= MAX_REPLY:
        raise SetupUnavailable("SETUP_UNAVAILABLE")
    try:
        data = json.loads(raw.decode("ascii"), object_pairs_hook=pairs)
        if type(data) is not dict:
            raise ValueError
        return data
    except (UnicodeError, ValueError, RecursionError):
        raise SetupUnavailable("SETUP_UNAVAILABLE") from None


class PinnedSetupHandoff:
    """Use control_plane.ssh_call(config, envelope), not a new SSH command."""

    def __init__(self, config, transport, release_sha, request):
        if (not TARGET.fullmatch(config.target_id)
                or not SHA.fullmatch(release_sha)
                or not isinstance(request, InstallRequest)
                or not DIGEST.fullmatch(request.artifact_sha256)
                or not ID.fullmatch(request.authorization_id)):
            raise SetupUnavailable("CONFIGURATION_INVALID")
        self.config = config
        self.transport = transport
        self.release = release_sha
        self.request = request
        self.operation = None
        self.consumed = False

    def meta(self, request):
        if request != self.request:
            raise SetupUnavailable("CONFIGURATION_INVALID")
        return {
            "target_id": self.config.target_id,
            "release_sha": self.release,
            "artifact_sha256": request.artifact_sha256,
            "authorization_id": request.authorization_id,
        }

    def call(self, request, command, expected, extra=None):
        meta = self.meta(request)
        envelope = {"command": command, **meta, **(extra or {})}
        try:
            reply = decode_reply(self.transport(self.config, envelope))
            if (set(reply) != set(meta) | set(expected)
                    or any(reply[k] != v for k, v in meta.items())):
                raise SetupUnavailable("SETUP_UNAVAILABLE")
            return reply
        except Exception:
            # SSH errors, remote data and credentials must not be returned.
            raise SetupUnavailable("SETUP_UNAVAILABLE") from None
        finally:
            envelope.clear()

    def readiness(self, request):
        try:
            result = self.call(request, "setup_readiness",
                               {"status"})
            return result["status"] == "READY"
        except SetupUnavailable:
            return False

    def gate(self, request):
        if self.operation is not None:
            return None
        result = self.call(request, "setup_claim",
                           {"status", "operation_id"})
        if (result["status"] != "CLAIMED"
                or not isinstance(result["operation_id"], str)
                or not ID.fullmatch(result["operation_id"])):
            return None
        self.operation = result["operation_id"]
        return InstallClaim(self.operation, request.artifact_sha256,
                            request.authorization_id, True, True)

    def handoff(self, claim, domain, telegram, ton):
        if (self.consumed or not self.operation or claim != InstallClaim(
                self.operation, self.request.artifact_sha256,
                self.request.authorization_id, True, True)):
            raise SetupUnavailable("INVALID_CLAIM")
        # Consume locally before any network action. Unknown means reconcile.
        operation = self.operation
        self.consumed = True
        data = {"operation_id": operation, "domain": domain,
                "telegram": telegram, "ton": ton}
        try:
            result = self.call(self.request, "setup_prepare",
                               {"operation_id", "status"}, extra=data)
            if (result["operation_id"] != operation
                    or result["status"] != "PREPARED"):
                raise SetupUnavailable("RECONCILE_REQUIRED")
            return "accepted"
        finally:
            data.clear()

    def status(self, operation_id):
        if not ID.fullmatch(operation_id):
            raise SetupUnavailable("INVALID_OPERATION")
        result = self.call(self.request, "setup_status",
                           {"operation_id", "status"},
                           extra={"operation_id": operation_id})
        if (result["operation_id"] != operation_id
                or result["status"] not in {
                    "CLAIMED", "PREPARING", "PREPARED", "RECONCILE_REQUIRED"
                }):
            raise SetupUnavailable("RECONCILE_REQUIRED")
        return result["status"]
