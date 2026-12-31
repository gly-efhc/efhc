"""Synthetic offline checks; no real key, network, provider, or VPS."""
from __future__ import annotations

import base64
import contextlib
import io
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from bridge.backup_delivery import (
    FIXTURE, FIXTURE_SHA256, DeliveryUnavailable, FixtureClaim,
    FixtureConfig, make_fixture_handler,
)
from bridge.test_control_plane import Socket


PASSWORD = b"anonymous-test-fixture-password-0000"
ORIGIN = "https://fixture.invalid"
AUTH = b"Authorization: Basic " + base64.b64encode(b"owner:" + PASSWORD)
FORM = (
    b"Origin: https://fixture.invalid\r\n"
    b"Content-Type: application/x-www-form-urlencoded\r\n"
    b"Content-Length: 0"
)


def http(handler, method, path, headers=()):
    request = method + b" " + path + b" HTTP/1.0\r\n"
    request += b"".join(header + b"\r\n" for header in headers) + b"\r\n"
    connection = Socket(request)
    logs = io.StringIO()
    with contextlib.redirect_stderr(logs):
        handler(connection, ("127.0.0.1", 12345), Mock())
    assert logs.getvalue() == ""
    header, body = bytes(connection.output).split(b"\r\n\r\n", 1)
    assert PASSWORD not in header + body
    return int(header.split()[1]), header, body


class BackupDeliveryFixtureTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.config = FixtureConfig(PASSWORD, ORIGIN, time.time() + 300)
        self.claim = FixtureClaim(self.directory)
        self.handler = make_fixture_handler(self.config, self.claim)

    def test_health_and_authenticated_page(self):
        self.assertEqual(http(self.handler, b"GET", b"/health")[0], 200)
        code, header, _ = http(self.handler, b"GET", b"/backup")
        self.assertEqual(code, 401)
        self.assertIn(b"WWW-Authenticate: Basic", header)
        code, header, body = http(self.handler, b"GET", b"/backup", [AUTH])
        self.assertEqual(code, 200)
        self.assertIn(FIXTURE_SHA256.encode(), body)
        self.assertIn(b"Cache-Control: no-store", header)
        self.assertIn(b"frame-ancestors 'none'", header)
        self.assertNotIn(FIXTURE, body)
        self.assertFalse((self.directory / "claimed").exists())

    def test_no_claim_before_valid_request(self):
        claim = Mock()
        handler = make_fixture_handler(self.config, claim)
        for headers, code in (
            ([], 401),
            ([b"Authorization: Basic invalid"], 401),
            ([AUTH, AUTH, FORM], 401),
            ([AUTH], 403),
            ([AUTH, FORM.replace(b"fixture.invalid", b"foreign.invalid")], 403),
            ([AUTH, FORM, b"Content-Length: 0"], 403),
            ([AUTH, FORM, b"Transfer-Encoding: chunked"], 403),
        ):
            self.assertEqual(http(handler, b"POST", b"/backup/download", headers)[0], code)
        for path in (b"/operations", b"/backup/download?token=anything",
                     b"/backup/download/../../file"):
            self.assertEqual(http(handler, b"POST", path, [AUTH, FORM])[0], 404)
        claim.claim.assert_not_called()

    def test_attachment_and_restart_replay_denied(self):
        code, header, data = http(self.handler, b"POST", b"/backup/download", [AUTH, FORM])
        self.assertEqual(code, 200)
        self.assertEqual(data, FIXTURE)
        self.assertIn(b'Content-Disposition: attachment; filename="efhc-backup-fixture.txt"', header)
        self.assertIn(b"Cache-Control: no-store", header)
        marker = self.directory / "claimed"
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        restarted = make_fixture_handler(self.config, FixtureClaim(self.directory))
        code, _, body = http(restarted, b"POST", b"/backup/download", [AUTH, FORM])
        self.assertEqual(code, 410)
        self.assertNotIn(FIXTURE, body)

    def test_concurrent_claim_and_expiry(self):
        def attempt(_):
            try:
                return FixtureClaim(self.directory).claim(self.config.expires_at)
            except DeliveryUnavailable:
                return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(attempt, range(8)))
        self.assertEqual(results.count(FIXTURE), 1)
        self.assertEqual(results.count(None), 7)
        with patch("bridge.backup_delivery.time.time", return_value=self.config.expires_at + 1):
            self.assertEqual(http(self.handler, b"POST", b"/backup/download", [AUTH, FORM])[0], 403)

    def test_insecure_path_and_other_bytes_denied(self):
        self.directory.chmod(0o755)
        with self.assertRaises(DeliveryUnavailable):
            self.claim.claim(self.config.expires_at)
        self.directory.chmod(0o700)
        other = Mock()
        other.claim.return_value = b"NEVER RETURN THIS"
        code, _, body = http(make_fixture_handler(self.config, other),
                             b"POST", b"/backup/download", [AUTH, FORM])
        self.assertEqual(code, 503)
        self.assertNotIn(b"NEVER RETURN THIS", body)

    def test_interrupted_after_claim_requires_explicit_review(self):
        class BrokenSocket(Socket):
            def sendall(self, data):
                if data == FIXTURE:
                    raise BrokenPipeError()
                super().sendall(data)
        request = b"POST /backup/download HTTP/1.0\r\n" + AUTH + b"\r\n" + FORM + b"\r\n\r\n"
        self.handler(BrokenSocket(request), ("127.0.0.1", 12345), Mock())
        self.assertTrue((self.directory / "claimed").exists())
        self.assertEqual(http(self.handler, b"POST", b"/backup/download", [AUTH, FORM])[0], 410)

    def test_invalid_configuration_fails_closed(self):
        for password, origin, expiry in (
            (b"weak", ORIGIN, time.time() + 300),
            (PASSWORD, "http://fixture.invalid", time.time() + 300),
            (PASSWORD, ORIGIN + "?key=x", time.time() + 300),
            (PASSWORD, ORIGIN, time.time() + 901),
        ):
            with self.assertRaises(DeliveryUnavailable):
                FixtureConfig(password, origin, expiry)


if __name__ == "__main__":
    unittest.main()
