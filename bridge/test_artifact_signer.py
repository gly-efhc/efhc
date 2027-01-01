"""Synthetic signer contract; disposable keys and fixtures only."""
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

from bridge.artifact_signer import (
    BACKUP, BUNDLE, SFX, ZIP, checked_members, check_bundle, config, git_hash, sha, sign_exact,
)
from bridge import artifact_signer_transport as remote
from bridge.signing_enrollment_worker import fingerprint, gpg, kill_agent


def json_file(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="ascii")


class ArtifactSignerTest(unittest.TestCase):
    def fixture(self, bundle):
        tree, base, public, backend = ("1" * 40, "2" * 40, "3" * 40, "4" * 40)
        raw = "tree " + tree + "\nparent " + base + "\n\nsynthetic\n"
        source = git_hash("commit", raw.encode())
        (bundle / SFX).write_bytes(b"synthetic artifact; never executed")
        (bundle / "sfx_verify.py").write_bytes(b"# fixture, never executed\n")
        c = {
            "claim": "a" * 64, "artifact_sha256": "b" * 64, "artifact_size": 123,
            "backup_sha256": "c" * 64, "backup_size": 123,
            "fingerprint": "D" * 40, "source_sha": source, "source_tree": tree,
            "base_sha": base, "public_sha": public, "backend_sha": backend,
            "sfx_sha256": sha(bundle / SFX), "sfx_bytes": (bundle / SFX).stat().st_size,
            "inner_zip_sha256": "e" * 64, "inner_zip_bytes": 123,
            "verifier_blob_sha": git_hash("blob", (bundle / "sfx_verify.py").read_bytes()),
            "expires_at": int(time.time()) + 300,
        }
        for name, digest in ((SFX, c["sfx_sha256"]), (ZIP, c["inner_zip_sha256"])):
            (bundle / (name + ".sha256")).write_text(digest + "  " + name + "\n", encoding="ascii")
        manifest = {"schema": 1, "platform": "fixture", "version": "1.0.0",
                    "release_sha": source, "public_sha": public, "backend_sha": backend,
                    "zip_name": ZIP, "zip_sha256": c["inner_zip_sha256"], "zip_bytes": 123,
                    "update_policy": {"database_migration_class": "NO_DATABASE_CHANGE"}}
        json_file(bundle / "SFX_MANIFEST.json", manifest)
        c["manifest_sha256"] = sha(bundle / "SFX_MANIFEST.json")
        evidence = {
            "status": "UNSIGNED_OFFICIAL_CANDIDATE", "version": "1.0.0", "series": "0001",
            "source_sha": source, "source_tree": tree, "base_sha": base, "public_sha": public,
            "backend_sha": backend, "sfx_sha256": c["sfx_sha256"], "sfx_bytes": c["sfx_bytes"],
            "inner_zip": ZIP, "inner_zip_sha256": c["inner_zip_sha256"], "inner_zip_bytes": 123,
            "inventory": {ZIP: c["inner_zip_sha256"]}, "layout": "PASS", "makeself": "2.5.0",
            "inner_verify": "PASS", "check_extract": "PASS", "signature": "NOT_CREATED",
            "inspect": "AFTER_SIGNATURE", "runtime": "NOT_RUN", "publication": "NOT_PUBLISHED"}
        json_file(bundle / "PACKAGING_EVIDENCE.json", evidence)
        json_file(bundle / "SOURCE_PROVENANCE.json",
                  {"patch": {}, "source_commit_raw": raw, "source_tree": tree,
                   "build_evidence": evidence})
        return config(json.dumps(c))

    def test_pins_allowlist_and_mutation(self):
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            bundle = work / "bundle"
            bundle.mkdir()
            c = self.fixture(bundle)
            path = work / "archive.tar.gz"
            with tarfile.open(path, "w:gz") as archive:
                for name in BUNDLE:
                    archive.add(bundle / name, arcname=name, recursive=False)
            checked_members(path, work / "extracted", BUNDLE, {SFX: 1024})
            check_bundle(work / "extracted", c)
            (work / "extracted" / SFX).write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                check_bundle(work / "extracted", c)
            with tarfile.open(path, "w:gz") as archive:
                archive.add(bundle / SFX, arcname="../" + SFX)
            with self.assertRaises(ValueError):
                checked_members(path, work / "unsafe", BUNDLE, {})
            with self.assertRaises(ValueError):
                config(json.dumps(dict(c, expires_at=1)))

    def test_explicit_qualified_additive_policy_matches_exact_manifest(self):
        with tempfile.TemporaryDirectory() as name:
            bundle = Path(name)
            legacy = self.fixture(bundle)
            check_bundle(bundle, legacy)
            check_bundle(bundle, config(json.dumps(dict(
                legacy, migration_class="NO_DATABASE_CHANGE"))))
            manifest_path = bundle / "SFX_MANIFEST.json"
            manifest = json.loads(manifest_path.read_bytes())
            manifest["update_policy"]["database_migration_class"] = (
                "ADDITIVE_APPROVED_TABLES")
            json_file(manifest_path, manifest)
            pinned = dict(legacy, manifest_sha256=sha(manifest_path))
            # A matching hash alone does not authorize additive migration.
            with self.assertRaises(ValueError):
                check_bundle(bundle, config(json.dumps(pinned)))
            explicit = dict(pinned, migration_class="ADDITIVE_APPROVED_TABLES")
            check_bundle(bundle, config(json.dumps(explicit)))
            with self.assertRaises(ValueError):
                check_bundle(bundle, config(json.dumps(dict(
                    pinned, migration_class="NO_DATABASE_CHANGE"))))
            for rejected in ("UNKNOWN", "", None, True, [], {}):
                with self.assertRaises(ValueError):
                    config(json.dumps(dict(pinned, migration_class=rejected)))
            manifest["update_policy"]["unapproved"] = True
            json_file(manifest_path, manifest)
            with self.assertRaises(ValueError):
                check_bundle(bundle, config(json.dumps(dict(
                    explicit, manifest_sha256=sha(manifest_path)))))

    def test_disposable_signature_and_public_verification(self):
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            bundle, key, source = (work / k for k in ("bundle", "key", "source"))
            for folder in (bundle, key, source):
                folder.mkdir(mode=0o700)
            c = self.fixture(bundle)
            password = b"disposable synthetic signing test"
            try:
                gpg(source, ["--quick-generate-key", "EFHC disposable test", "ed25519",
                             "sign", "0"], password)
                identity = fingerprint(source, secret=True)
                (key / "private-key.asc").write_bytes(gpg(
                    source, ["--armor", "--export-secret-keys", identity], password))
                (key / "public-key.asc").write_bytes(gpg(
                    source, ["--armor", "--export", identity]))
                (key / "fingerprint.txt").write_text(identity + "\n", encoding="ascii")
                (key / "inner-passphrase.txt").write_bytes(password + b"\n")
                c["fingerprint"] = identity
                sign_exact(bundle, key, work, c)
                self.assertTrue((bundle / (SFX + ".sig")).is_file())
                receipt = json.loads((bundle / "SIGNING_EVIDENCE.json").read_bytes())
                self.assertEqual(receipt["verification"], "DETACHED_VALID")
                self.assertFalse((work / "gnupg").exists())
                self.assertFalse((work / "verify").exists())
                self.assertEqual(sha(bundle / SFX), c["sfx_sha256"])
            finally:
                kill_agent(source)

    def test_fixed_transport_claim_read_and_store_once(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "artifacts"
            folder = root / ("a" * 64)
            folder.mkdir(parents=True, mode=0o700)
            root.chmod(0o700)
            data = b"synthetic ciphertext"
            path = folder / "ciphertext.cms"
            path.write_bytes(data)
            path.chmod(0o600)
            digest = hashlib.sha256(data).hexdigest()
            expiry = int(time.time()) + 300
            with patch.object(remote, "ROOT", root):
                out = io.BytesIO()
                remote.operate("claim", "a" * 64, expiry, len(data), digest, io.BytesIO(), out)
                self.assertEqual(out.getvalue(), b"CLAIMED\n")
                out = io.BytesIO()
                remote.operate("status", "a" * 64, expiry, len(data), digest, io.BytesIO(), out)
                self.assertEqual(json.loads(out.getvalue()), {"status": "RECONCILE_REQUIRED"})
                with self.assertRaises(OSError):
                    remote.operate("claim", "a" * 64, expiry, len(data), digest, io.BytesIO(), out)
                out = io.BytesIO()
                remote.operate("read-artifact", "a" * 64, expiry, len(data), digest, io.BytesIO(), out)
                self.assertEqual(out.getvalue(), data)
                out = io.BytesIO()
                remote.operate("store-signed", "a" * 64, expiry, len(data), digest, io.BytesIO(data), out)
                self.assertEqual(out.getvalue(), b"STORED\n")
                self.assertEqual((folder / "signing" / "signed.tar.gz").read_bytes(), data)
                with self.assertRaises(ValueError):
                    remote.operate("store-signed", "a" * 64, expiry, len(data), digest, io.BytesIO(data), out)
