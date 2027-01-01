from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts/release"))
from initial_setup_portal import SetupRequestPolicy


class PortalPolicyTest(unittest.TestCase):
    def test_private_origin_and_secret(self):
        policy = SetupRequestPolicy(8787, "secret")
        self.assertTrue(policy.authorized(
            "127.0.0.1:8787", "http://127.0.0.1:8787", "secret",
        ))
        for host, origin, token in (
            ("external.example", "http://127.0.0.1:8787", "secret"),
            ("127.0.0.1:8787", "https://external.example", "secret"),
            ("127.0.0.1:8787", "http://127.0.0.1:8787", "wrong"),
            ("127.0.0.1:8787", None, "secret"),
        ):
            self.assertFalse(policy.authorized(host, origin, token))

    def test_upload_is_bounded_and_not_chunked(self):
        policy = SetupRequestPolicy(8787, "secret")
        self.assertEqual(policy.length("32", None, 100), 32)
        for length, encoding in (
            ("101", None), ("0", None), ("-1", None),
            ("32", "chunked"), (None, None), ("+32", None),
        ):
            with self.assertRaises(ValueError):
                policy.length(length, encoding, 100)

    def test_mobile_requires_https_forwarded_transport(self):
        policy = SetupRequestPolicy(8787, "secret", "efhc.example.net")
        self.assertFalse(policy.transport("http"))
        self.assertFalse(policy.transport(None))
        self.assertTrue(policy.transport("https"))
        self.assertTrue(policy.authorized(
            "efhc.example.net", "https://efhc.example.net", "secret",
        ))
        self.assertFalse(policy.authorized(
            "efhc.example.net", "http://efhc.example.net", "secret",
        ))


class PortalRequestTest(unittest.TestCase):
    def test_isolated_local_upload_and_single_choice(self):
        from http.client import HTTPConnection
        import tempfile
        import threading
        import time
        from initial_setup_portal import SetupServer

        with tempfile.TemporaryDirectory() as directory:
            with SetupServer(
                0, "test-token", Path(directory), 128,
                time.monotonic() + 30,
            ) as server:
                worker = threading.Thread(target=server.serve_forever)
                worker.start()

                def post(path, content, token="test-token",
                         content_type="application/octet-stream"):
                    conn = HTTPConnection("127.0.0.1", server.server_port,
                                          timeout=2)
                    try:
                        conn.request("POST", path, content, {
                            "Origin": server.policy.origin,
                            "X-EFHC-Setup": token,
                            "Content-Type": content_type,
                        })
                        response = conn.getresponse()
                        response.read()
                        return response.status
                    finally:
                        conn.close()

                try:
                    self.assertEqual(post("/upload/archive", b"x",
                                          token="wrong"), 403)
                    self.assertEqual(post("/upload/archive", b"x" * 129), 400)
                    self.assertEqual(post("/upload/archive", b"synthetic"), 200)
                    self.assertEqual(post("/upload/key", b"synthetic-key"), 200)
                    self.assertEqual(post("/commission",
                        b'{"mode":"import","source_stopped":false}',
                        content_type="application/json"), 400)
                    self.assertEqual(post("/commission",
                        b'{"mode":"import","source_stopped":true}',
                        content_type="application/json"), 200)
                    self.assertEqual(server.selection, "import")
                    self.assertEqual(post("/upload/key", b"repeat"), 403)
                    self.assertEqual(
                        (Path(directory) / "old.key").read_bytes(),
                        b"synthetic-key",
                    )
                finally:
                    server.shutdown()
                    worker.join()
