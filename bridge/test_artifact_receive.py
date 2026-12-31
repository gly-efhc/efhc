"""Synthetic receiver acceptance, rejection, expiry and durable replay tests."""
import hashlib
import io
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from bridge.artifact_receive import LIMIT, Replay, make_artifact_handler, read_config
from bridge.artifact_receive_worker import receive
from bridge.control_plane import PreflightHandler
from bridge.test_signing_enrollment import http

TOKEN = "A" * 43
CLAIM = hashlib.sha256(TOKEN.encode()).hexdigest()
DATA = b"synthetic artifact fixture"
DIGEST = hashlib.sha256(DATA).hexdigest()


def headers(data=DATA):
    return [
        b"Authorization: Bearer " + TOKEN.encode(),
        b"Content-Type: application/octet-stream",
        b"Content-Length: " + str(len(data)).encode(),
        b"X-EFHC-Artifact-SHA256: " + hashlib.sha256(data).hexdigest().encode(),
    ]


class ArtifactReceiveTest(unittest.TestCase):
    def test_config_and_expiry(self):
        expiry = int(time.time()) + 300
        self.assertEqual(read_config({"BRIDGE_ARTIFACT_TOKEN_SHA256": CLAIM,
                                      "BRIDGE_ARTIFACT_EXPIRES_AT": str(expiry)}),
                         (CLAIM, expiry))
        with self.assertRaises(ValueError):
            read_config({"BRIDGE_ARTIFACT_TOKEN_SHA256": CLAIM,
                         "BRIDGE_ARTIFACT_EXPIRES_AT": "1"})

    def test_http_requires_auth_exact_digest_and_framing(self):
        store = Mock()
        def verify(source, length, digest):
            self.assertEqual((source.read(), length, digest), (DATA, len(DATA), DIGEST))
        store.put.side_effect = verify
        handler = make_artifact_handler(PreflightHandler, CLAIM, int(time.time()) + 300, store)
        url = b"/artifact-receive"
        self.assertEqual(http(handler, b"GET", url)[0], 404)
        self.assertEqual(http(handler, b"POST", url, headers()[1:], DATA)[0], 403)
        self.assertEqual(http(handler, b"POST", url, headers() + [b"Content-Length: 1"], DATA)[0], 400)
        self.assertEqual(http(handler, b"POST", url, headers() + [b"Transfer-Encoding: chunked"], DATA)[0], 400)
        self.assertEqual(http(handler, b"POST", url, headers(), b"x" * len(DATA))[0], 400)
        huge = headers()
        huge[2] = b"Content-Length: " + str(LIMIT + 1).encode()
        self.assertEqual(http(handler, b"POST", url, huge)[0], 413)
        store.put.assert_not_called()
        code, _, body = http(handler, b"POST", url, headers(), DATA)
        self.assertEqual(code, 201)
        self.assertNotIn(TOKEN.encode(), body)
        self.assertIn(DIGEST.encode(), body)
        store.put.assert_called_once()
        store.put.side_effect = Replay("synthetic")
        self.assertEqual(http(handler, b"POST", url, headers(), DATA)[0], 409)
        expired = make_artifact_handler(PreflightHandler, CLAIM, 1, store)
        self.assertEqual(http(expired, b"POST", url, headers(), DATA)[0], 410)

    def test_worker_claim_persists_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "claims"
            expiry = int(time.time()) + 300
            self.assertEqual(receive(root, CLAIM, expiry, len(DATA), DIGEST, io.BytesIO(DATA)),
                             "RECEIVED")
            output = root / CLAIM / "ciphertext.cms"
            self.assertEqual(output.read_bytes(), DATA)
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
            self.assertEqual(receive(root, CLAIM, expiry, len(DATA), DIGEST, io.BytesIO(DATA)),
                             "REPLAY")
            bad_claim = "b" * 64
            with self.assertRaises(ValueError):
                receive(root, bad_claim, expiry, len(DATA), DIGEST, io.BytesIO(b""))
            self.assertEqual(receive(root, bad_claim, expiry, len(DATA), DIGEST, io.BytesIO(DATA)),
                             "REPLAY")
            self.assertFalse((root / bad_claim / "ciphertext.cms").exists())
            self.assertEqual(output.read_bytes(), DATA)
