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



class PinnedTransportFixtureTest(unittest.TestCase):
    def setUp(self):
        from bridge import control_plane
        from bridge.backup_delivery_transport import PinnedFixtureClaim
        self.control = control_plane
        self.expected = "SHA256:" + "A" * 43
        self.pin = "SHA256:" + "B" * 43
        self.expiry = int(time.time()) + 300
        self.claim = PinnedFixtureClaim(self.expected, "192.0.2.1",
                                       self.pin, self.control)

    def test_pinned_fixed_remote_claim_only_after_auth(self):
        from bridge.backup_delivery_transport import _REMOTE_FIXTURE
        compile(_REMOTE_FIXTURE, "<fixture>", "exec")
        def reply(argv):
            self.assertIn("StrictHostKeyChecking=yes", argv)
            known = next(x.split("=", 1)[1] for x in argv
                         if x.startswith("UserKnownHostsFile="))
            self.assertEqual(Path(known).read_bytes(),
                             b"192.0.2.1 ssh-ed25519 fixture\n")
            self.assertEqual(Path(known).stat().st_mode & 0o777, 0o600)
            args = __import__("shlex").split(argv[-1])
            self.assertEqual(args, ["/usr/bin/python3", "-c",
                                    _REMOTE_FIXTURE, str(self.expiry)])
            self.assertIn("os.O_EXCL", _REMOTE_FIXTURE)
            return FIXTURE
        config = FixtureConfig(PASSWORD, ORIGIN, self.expiry)
        handler = make_fixture_handler(config, self.claim)
        with patch.object(self.control, "verified_bootstrap_identity",
                          return_value=contextlib.nullcontext("fixture-key")) as key, \
                patch.object(self.control, "scan_host_key",
                             return_value=(self.pin, b"ssh-ed25519 fixture\n")), \
                patch.object(self.control, "bootstrap_ssh_read",
                             side_effect=reply) as ssh:
            self.assertEqual(http(handler, b"POST", b"/backup/download")[0], 401)
            self.assertEqual(http(handler, b"GET", b"/backup", [AUTH])[0], 200)
            key.assert_not_called()
            ssh.assert_not_called()
            self.assertEqual(http(handler, b"POST", b"/backup/download", [AUTH, FORM])[2],
                             FIXTURE)
            key.assert_called_once_with(self.expected)
            ssh.assert_called_once()

    def test_wrong_host_or_response_fails_closed(self):
        with patch.object(self.control, "verified_bootstrap_identity",
                          return_value=contextlib.nullcontext("fixture-key")):
            with patch.object(self.control, "scan_host_key",
                              return_value=(self.expected, b"ssh-ed25519 fixture\n")), \
                    patch.object(self.control, "bootstrap_ssh_read") as ssh:
                with self.assertRaises(DeliveryUnavailable):
                    self.claim.claim(self.expiry)
                ssh.assert_not_called()
            with patch.object(self.control, "scan_host_key",
                              return_value=(self.pin, b"ssh-ed25519 fixture\n")), \
                    patch.object(self.control, "bootstrap_ssh_read",
                                 return_value=b"OTHER DATA"):
                with self.assertRaises(DeliveryUnavailable):
                    self.claim.claim(self.expiry)

    def test_owner_file_and_expiry_configuration(self):
        from bridge.backup_delivery_transport import read_config
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture"
            path.write_bytes(PASSWORD + b"\n")
            with patch("bridge.backup_delivery_transport.OWNER_SECRET", path), \
                    patch.dict("os.environ", {
                        "BRIDGE_BACKUP_FIXTURE_EXPIRES_AT": str(self.expiry),
                        "BRIDGE_BACKUP_OWNER_ORIGIN": ORIGIN,
                    }, clear=True):
                config = read_config()
                self.assertEqual(config.password, PASSWORD)
                self.assertEqual(config.expires_at, self.expiry)
                path.write_bytes(b"weak")
                with self.assertRaises(DeliveryUnavailable):
                    read_config()


if __name__ == "__main__":
    unittest.main()
