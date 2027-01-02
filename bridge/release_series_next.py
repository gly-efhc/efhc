"""Read-only qualification for the 0005 -> numbered 0006 Bridge transition.

No transport, worker replacement, staging or apply command is exposed here.
An eventual production controller must bind its approval to the immutable
candidate receipt and independently prove these facts on the protected host.
"""
import hashlib
import json
import re

from bridge import release_apply as trust
from bridge import release_update_next as legacy
from bridge import signed_verify_worker as verifier
from bridge.signed_verify import verified_result

PRIOR = dict(legacy.RECOVERY_TARGET)
TARGET_VERSION = "1.0.2"
TARGET_SERIES = "0006"
TARGET_IDENTITY = TARGET_VERSION + "." + TARGET_SERIES
APPROVED_SIGNATURE = "1c989532ade31e68e852bc0aeab6e48750c0d76dd82835edc3ffc82f3304493a"
APPROVED_KEYRING = "2c3828517a3cee4ebed097a8d5d07463e63d2ef8f9fb5442699f1d7e4f7e8c30"
APPROVED_TARGET = {
    "version": TARGET_VERSION, "series": TARGET_SERIES,
    "claim": "9622d77c9747954f89f577d86a63a04c7eddaa7e3b8fc039cfd56f52f2b47e85",
    "signed_sha256": "6a5a786b2e0f7370b961d61b733b36430c73b0f8c3f3dbcaf8d018351443ad9a",
    "signed_size": 11359502,
    "sfx_sha256": "83ba5453fef15a7ba218ec9b8b80767c1a4ff6a1b3145a83257e3eb9965dcd3c",
    "sfx_bytes": 11549184,
    "inner_zip_sha256": "2ffe76b511655701a4541c728f743616a4fd34842290115a2c2ef34b61885244",
    "inner_zip_bytes": 11493153,
    "manifest_sha256": "8c25f988aec4d48067cce5d3efaf51d604c7bd1da82aa779ce98407f19c0745a",
    "source_sha": "9f22b22bbb2627f68b0b39e7b2bda2c2db53be2a",
    "source_tree": "66979638962e9186e15cd6cf569d6fa6a627337e",
    "verifier_blob_sha": "3efefde43ebae5adac61de99e972f02b33504e06",
    "fingerprint": "E736775540D72A4F455D1E57C19722803B9A1687",
}
EXPECTED_OLD_WORKER = "90311e80b1d082ee6ff1dc839d7c51e3f104ae55c66685657ff3873fabb23a6c"
PRIOR_IDENTITY = PRIOR["version"]  # 0005 used a legacy inner ZIP and active dir.


def operation_id(source, artifact):
    return hashlib.sha256(("EFHC-UPDATE:" + source + ":" + artifact).encode()).hexdigest()[:32]


def signed_candidate(raw, approved, approved_signature):
    """Match a separately authorized exact immutable target, not a caller claim."""
    value = json.loads(raw)
    if type(value) is not dict or set(value) != {"expected", "verified"}:
        raise ValueError("candidate envelope")
    c = verifier.config(json.dumps(value["expected"]))
    receipt = value["verified"]
    # Approval must be exact, including all named digests and byte counts;
    # expiry is a fresh transport window, not part of artifact identity.
    if (type(approved) is not dict or approved != {
            k: v for k, v in c.items() if k != "expires_at"}
            or (c.get("version"), c.get("series")) != (TARGET_VERSION, TARGET_SERIES)
            or c["source_sha"] == PRIOR["source_sha"]
            or c["sfx_sha256"] == PRIOR["sfx_sha256"]
            or not verified_result(receipt, c).startswith("BRIDGE_SIGNED_VERIFY_PASS ")
            or receipt["signature_sha256"] != approved_signature
            or receipt["keyring_sha256"] != trust.KEYRING_SHA
            or c["fingerprint"] != trust.FINGERPRINT):
        raise ValueError("candidate pins")
    return c, receipt


def configured_candidate(raw):
    if trust.KEYRING_SHA != APPROVED_KEYRING:
        raise ValueError("trusted keyring changed")
    return signed_candidate(raw, APPROVED_TARGET, APPROVED_SIGNATURE)


def prior_worker_receipt(record, target_id):
    """The completed historical 0005 operation remains authoritative."""
    expected = {
        "status": "SUCCEEDED", "action": "update",
        "operation_id": operation_id(PRIOR["source_sha"], PRIOR["sfx_sha256"]),
        "target_id": target_id,
        "release_sha": PRIOR["source_sha"], "artifact_sha256": PRIOR["sfx_sha256"],
        "observed_release_sha": PRIOR["source_sha"],
        "observed_version": PRIOR["version"], "health_ok": True,
    }
    if record != expected:
        raise ValueError("prior worker receipt")


def prior_active_proof(proof):
    """Only categorical booleans and immutable identities, no credentials."""
    expected = {
        "active_release_id": PRIOR_IDENTITY,
        "active_source": PRIOR["source_sha"],
        "legacy_predecessor": {
            "version": PRIOR["version"], "series": PRIOR["series"],
            "source_commit": PRIOR["source_sha"],
            "zip_sha256": PRIOR["inner_zip_sha256"],
            "manifest_sha256": PRIOR["manifest_sha256"],
            "signer_fingerprint": trust.FINGERPRINT,
        },
        "retained_package_verified": True,
        "current_symlink_verified": True,
        "worker_journal_idle": True,
        "runtime_healthy": True,
        "verified_backup": True,
    }
    if proof != expected:
        raise ValueError("prior active proof")


def read_result(raw, c, target_id):
    """A numbered success requires full 0006 identity, never SemVer alone."""
    data = json.loads(raw)
    identity = {"operation_id": operation_id(c["source_sha"], c["sfx_sha256"]),
                "target_id": target_id}
    if type(data) is not dict or any(data.get(k) != v for k, v in identity.items()):
        raise ValueError("operation identity")
    status = data.get("status")
    if status == "NOT_FOUND":
        if data != {**identity, "status": "NOT_FOUND"}:
            raise ValueError("unexpected missing receipt")
        return data
    pinned = {**identity, "action": "update", "release_sha": c["source_sha"],
              "artifact_sha256": c["sfx_sha256"]}
    allowed = set(pinned) | {"status", "observed_release_sha", "observed_version",
                            "observed_release_id", "health_ok", "error_code"}
    if (set(data) - allowed
            or status not in {"PENDING", "RUNNING", "FAILED", "RECONCILE_REQUIRED", "SUCCEEDED"}
            or any(data.get(k) != v for k, v in pinned.items())):
        raise ValueError("operation receipt")
    if "observed_release_sha" in data and not re.fullmatch(r"[0-9a-f]{40}", data["observed_release_sha"]):
        raise ValueError("source metadata")
    if "observed_version" in data and not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,2}", data["observed_version"]):
        raise ValueError("version metadata")
    if "observed_release_id" in data and (
            not re.fullmatch(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}\.0(?!000)[0-9]{3}", data["observed_release_id"])
            or data["observed_release_id"].rsplit(".",1)[0]!=data.get("observed_version")):
        raise ValueError("numbered metadata")
    if "error_code" in data and not re.fullmatch(r"[A-Z_]{1,64}", data["error_code"]):
        raise ValueError("error code")
    if "health_ok" in data and type(data["health_ok"]) is not bool:
        raise ValueError("health proof")
    if status == "SUCCEEDED" and (
            data.get("observed_release_sha") != c["source_sha"]
            or data.get("observed_version") != TARGET_VERSION
            or data.get("observed_release_id") != TARGET_IDENTITY
            or data.get("health_ok") is not True
            or "error_code" in data):
        raise ValueError("unproven numbered success")
    return data


def post_proof(proof, c, *, rollback=False):
    """Rollback is an explicit separate outcome, never update success."""
    expected = {
        "status": "ROLLED_BACK" if rollback else "SUCCESS",
        "active_release_id": PRIOR_IDENTITY if rollback else TARGET_IDENTITY,
        "active_source": PRIOR["source_sha"] if rollback else c["source_sha"],
        "db_unchanged": True, "env_unchanged": True,
        "prior_verified_backup": True, "runtime_healthy": True,
    }
    if proof != expected:
        raise ValueError("post update proof")
