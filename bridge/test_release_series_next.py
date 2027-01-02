"""Synthetic, offline proof for legacy 0005 -> numbered 0006."""
import json
import time
import unittest

from bridge import release_apply as trust
from bridge import release_series_next as series


class SeriesNextTest(unittest.TestCase):
    def target(self):
        c = {name: "a" * 64 for name in (
            "claim", "signed_sha256", "sfx_sha256", "manifest_sha256",
            "inner_zip_sha256")}
        c.update({name: "b" * 40 for name in ("source_sha", "source_tree", "verifier_blob_sha")})
        c.update({name: 123 for name in ("signed_size", "sfx_bytes", "inner_zip_bytes")})
        c.update(fingerprint=trust.FINGERPRINT, expires_at=int(time.time()) + 300,
                 version="1.0.2", series="0006")
        receipt = {k: v for k, v in c.items()
                   if k not in {"source_tree", "verifier_blob_sha", "expires_at"}}
        receipt.update(status="SIGNED_CANDIDATE_VERIFIED", extract="PASS", inner_verify="PASS",
                       inspect="PASS", runtime="NOT_RUN", publication="NOT_PUBLISHED",
                       signature_sha256="d" * 64, keyring_sha256=trust.KEYRING_SHA)
        approved = {k: v for k, v in c.items() if k != "expires_at"}
        return c, receipt, approved

    def test_exact_signed_candidate_and_approval(self):
        c, receipt, approved = self.target()
        raw = json.dumps({"expected": c, "verified": receipt})
        self.assertEqual(series.signed_candidate(raw, approved, "d" * 64), (c, receipt))
        for key in ("series", "source_sha", "inner_zip_sha256", "manifest_sha256", "sfx_sha256"):
            bad = dict(approved)
            bad[key] = "0005" if key == "series" else "f" * len(bad[key])
            with self.assertRaises(ValueError):
                series.signed_candidate(raw, bad, "d" * 64)
        with self.assertRaises(ValueError):
            series.signed_candidate(raw, approved, "f" * 64)

    def test_prior_proof_and_legacy_receipt(self):
        prior = series.PRIOR
        receipt = {
            "status": "SUCCEEDED", "action": "update", "target_id": "fixture",
            "operation_id": series.operation_id(prior["source_sha"], prior["sfx_sha256"]),
            "release_sha": prior["source_sha"], "artifact_sha256": prior["sfx_sha256"],
            "observed_release_sha": prior["source_sha"],
            "observed_version": "1.0.2", "health_ok": True,
        }
        series.prior_worker_receipt(receipt, "fixture")
        for bad in (dict(receipt, observed_version="1.0.1"),
                    dict(receipt, observed_release_sha="f" * 40),
                    dict(receipt, health_ok=False)):
            with self.assertRaises(ValueError):
                series.prior_worker_receipt(bad, "fixture")
        proof = {
            "active_release_id": "1.0.2", "active_source": prior["source_sha"],
            "legacy_predecessor": {
                "version": "1.0.2", "series": "0005",
                "source_commit": prior["source_sha"],
                "zip_sha256": prior["inner_zip_sha256"],
                "manifest_sha256": prior["manifest_sha256"],
                "signer_fingerprint": trust.FINGERPRINT,
            },
            "retained_package_verified": True, "current_symlink_verified": True,
            "worker_journal_idle": True, "runtime_healthy": True, "verified_backup": True,
        }
        series.prior_active_proof(proof)
        for bad in (dict(proof, active_release_id="1.0.2.0005"),
                    dict(proof, verified_backup=False),
                    dict(proof, worker_journal_idle=False),
                    dict(proof, legacy_predecessor=dict(proof["legacy_predecessor"],
                                                       zip_sha256="f" * 64))):
            with self.assertRaises(ValueError):
                series.prior_active_proof(bad)

    def test_numbered_readback_and_rollback_are_distinct(self):
        c, _, _ = self.target()
        reply = {
            "operation_id": series.operation_id(c["source_sha"], c["sfx_sha256"]),
            "target_id": "fixture", "action": "update", "status": "SUCCEEDED",
            "release_sha": c["source_sha"], "artifact_sha256": c["sfx_sha256"],
            "observed_release_sha": c["source_sha"], "observed_version": "1.0.2",
            "observed_release_id": "1.0.2.0006", "health_ok": True,
        }
        self.assertEqual(series.read_result(json.dumps(reply), c, "fixture"), reply)
        for bad in (dict(reply, observed_release_id="1.0.2.0005"),
                    dict(reply, observed_release_sha="f" * 40),
                    dict(reply, artifact_sha256="f" * 64),
                    dict(reply, health_ok=False),
                    {k: v for k, v in reply.items() if k != "observed_release_id"}):
            with self.assertRaises(ValueError):
                series.read_result(json.dumps(bad), c, "fixture")
        post = {"status": "SUCCESS", "active_release_id": "1.0.2.0006",
                "active_source": c["source_sha"], "db_unchanged": True,
                "env_unchanged": True, "prior_verified_backup": True, "runtime_healthy": True}
        series.post_proof(post, c)
        rolled = dict(post, status="ROLLED_BACK", active_release_id="1.0.2",
                      active_source=series.PRIOR["source_sha"])
        series.post_proof(rolled, c, rollback=True)
        with self.assertRaises(ValueError):
            series.post_proof(rolled, c)
