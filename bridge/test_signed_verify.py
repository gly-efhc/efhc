"""Synthetic unprivileged verification contract, no real artifact execution."""
import io
import json
from pathlib import Path
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

from bridge import signed_verify_worker as worker
from bridge.signed_verify import verified_result
from bridge import artifact_signer_transport as transport


class SignedVerifyTest(unittest.TestCase):
    def cfg(self):
        c = {name: "a" * 64 for name in (
            "claim", "signed_sha256", "sfx_sha256", "manifest_sha256", "inner_zip_sha256")}
        c.update({name: "b" * 40 for name in ("source_sha", "source_tree", "verifier_blob_sha")})
        c.update({name: 123 for name in ("signed_size", "sfx_bytes", "inner_zip_bytes")})
        c.update(fingerprint="C" * 40, expires_at=int(time.time()) + 300)
        return worker.config(json.dumps(c))

    def test_safe_receipt_and_no_apply(self):
        c = self.cfg()
        receipt = {k: c[k] for k in ("claim", "signed_sha256", "signed_size", "sfx_sha256",
            "sfx_bytes", "manifest_sha256", "inner_zip_sha256", "inner_zip_bytes",
            "fingerprint", "source_sha")}
        receipt.update(status="SIGNED_CANDIDATE_VERIFIED", extract="PASS", inner_verify="PASS",
                       inspect="PASS", runtime="NOT_RUN", publication="NOT_PUBLISHED",
                       signature_sha256="d" * 64, keyring_sha256="e" * 64)
        self.assertTrue(verified_result(receipt, c).startswith("BRIDGE_SIGNED_VERIFY_PASS "))
        with self.assertRaises(ValueError):
            verified_result(dict(receipt, inspect="FAIL"), c)
        compile(worker.SANDBOX, "<sandbox>", "exec")
        self.assertNotIn('"apply"', worker.SANDBOX)
        self.assertIn('"--noexec"', worker.SANDBOX)
        self.assertIn('"inspect"', worker.SANDBOX)

    def test_extract_rejects_non_allowlisted_path(self):
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            item = tarfile.TarInfo("../escape")
            item.size = 1
            tar.addfile(item, io.BytesIO(b"x"))
        archive.seek(0)
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                worker.extract(archive, Path(root), 0)

    def test_read_only_signer_recovery_status(self):
        import hashlib
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "claims"
            claim = "a" * 64
            folder = root / claim
            folder.mkdir(parents=True, mode=0o700)
            root.chmod(0o700)
            artifact = folder / "ciphertext.cms"
            data = b"synthetic artifact"
            artifact.write_bytes(data)
            artifact.chmod(0o600)
            digest = hashlib.sha256(data).hexdigest()
            args = (claim, int(time.time()) + 60, len(data), digest)
            with patch.object(transport, "ROOT", root):
                out = io.BytesIO()
                transport.operate("status", *args, io.BytesIO(), out)
                self.assertEqual(json.loads(out.getvalue()), {"status": "NOT_STARTED"})
                self.assertFalse((folder / "signing").exists())
                transport.operate("claim", *args, io.BytesIO(), io.BytesIO())
                out = io.BytesIO()
                transport.operate("status", *args, io.BytesIO(), out)
                self.assertEqual(json.loads(out.getvalue()), {"status": "RECONCILE_REQUIRED"})
                transport.operate("store-signed", *args, io.BytesIO(data), io.BytesIO())
                out = io.BytesIO()
                transport.operate("status", *args, io.BytesIO(), out)
                self.assertEqual(json.loads(out.getvalue()),
                                 {"status": "STORED", "sha256": digest, "size": len(data)})

    def test_delivery_requires_durable_pass_and_fixed_archive(self):
        import hashlib
        c = self.cfg()
        data = b"synthetic signed candidate"
        c["signed_size"] = len(data)
        c["signed_sha256"] = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as name:
            root = Path(name) / "claims"
            signing = root / c["claim"] / "signing"
            signing.mkdir(parents=True, mode=0o700)
            archive = signing / "signed.tar.gz"
            archive.write_bytes(data)
            archive.chmod(0o600)
            with patch.object(worker, "ROOT", root), patch.object(
                    worker, "verify_status", return_value={"status": "RECONCILE_REQUIRED"}):
                output = io.BytesIO()
                with self.assertRaises(ValueError):
                    worker.stream_signed(c, output)
                self.assertEqual(output.getvalue(), b"")
            receipt = {k: c[k] for k in ("claim", "signed_sha256", "signed_size", "sfx_sha256",
                "sfx_bytes", "manifest_sha256", "inner_zip_sha256", "inner_zip_bytes",
                "fingerprint", "source_sha")}
            receipt.update(status="SIGNED_CANDIDATE_VERIFIED", extract="PASS", inner_verify="PASS",
                           inspect="PASS", runtime="NOT_RUN", publication="NOT_PUBLISHED",
                           signature_sha256="d" * 64, keyring_sha256="e" * 64)
            with patch.object(worker, "ROOT", root), patch.object(
                    worker, "verify_status", return_value=receipt):
                output = io.BytesIO()
                worker.stream_signed(c, output)
                self.assertEqual(output.getvalue(), data)

    def test_library_stream_exact_size_and_no_foreign_host(self):
        from bridge.backup_delivery import DeliveryUnavailable
        from bridge.library_transfer import put_stream
        from unittest.mock import MagicMock
        headers = {"Content-Type": "application/octet-stream",
                   "x-ms-blob-content-type": "application/octet-stream",
                   "x-ms-blob-type": "BlockBlob", "x-ms-version": "2024-01-01"}
        with tempfile.TemporaryFile(mode="w+b") as source:
            source.write(b"fixture")
            source.flush()
            source.seek(0)
            opener = MagicMock()
            opener.open.return_value.__enter__.return_value.status = 201
            with patch("bridge.library_transfer.urllib.request.build_opener", return_value=opener):
                put_stream(source, 7, "application/octet-stream",
                           "https://fixture.oaiusercontent.com/upload?sig=fixture", headers)
                request = opener.open.call_args.args[0]
                self.assertEqual(request.get_method(), "PUT")
                self.assertEqual(request.get_header("Content-length"), "7")
                self.assertIs(request.data, source)
                with self.assertRaises(DeliveryUnavailable):
                    put_stream(source, 7, "application/octet-stream",
                               "https://foreign.invalid/upload?sig=fixture", headers)
                self.assertEqual(opener.open.call_count, 1)
