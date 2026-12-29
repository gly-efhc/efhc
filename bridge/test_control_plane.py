"""Synthetic tests: no real SSH, provider, credentials, or network."""
from __future__ import annotations

import io
import json
import unittest
from unittest.mock import Mock, patch

from bridge.control_plane import (
    Config, Invalid, MAX_REPLY, Uncertain, authorized, decode, encode,
    make_handler, perform, ssh_argv, ssh_call, validate_request,
)


class Socket:
    def __init__(self, request: bytes):
        self.input = io.BytesIO(request)
        self.output = bytearray()

    def settimeout(self, _value):
        pass

    def makefile(self, _mode, *_args, **_kwargs):
        return self.input

    def sendall(self, data):
        self.output.extend(data)


def http(handler, request):
    connection = Socket(request)
    handler(connection, ("127.0.0.1", 12345), Mock())
    headers, body = bytes(connection.output).split(b"\r\n\r\n", 1)
    return int(headers.split()[1]), json.loads(body)


class ControlPlaneTest(unittest.TestCase):
    def setUp(self):
        self.config = Config("fixture", b"x" * 32, "fixture.invalid", "deploy", 22,
                             "/fixture/key", "/fixture/known_hosts")
        self.request = {"operation_id": "a" * 32, "target_id": "fixture",
                        "action": "update", "release_sha": "b" * 40,
                        "artifact_sha256": "c" * 64}
        self.envelope = {"command": "submit", "request": self.request}
        self.response = {**self.request, "status": "RUNNING"}
        self.transport = Mock(return_value=encode(self.response))

    def test_exact_request_schema(self):
        self.assertEqual(validate_request(self.request, "fixture"), self.request)
        for patch in ({"action": "rollback"}, {"action": "shell"}, {"host": "bad"},
                      {"operation_id": "a" * 31}, {"target_id": "other"},
                      {"release_sha": "B" * 40}, {"artifact_sha256": "0" * 63}):
            with self.subTest(patch=patch), self.assertRaises(Invalid):
                validate_request({**self.request, **patch}, "fixture")
        with self.assertRaises(Invalid):
            validate_request({**self.request, "action": "diagnose"}, "fixture")
        self.assertEqual(validate_request({
            "operation_id": "a" * 32, "target_id": "fixture", "action": "diagnose"
        }, "fixture")["action"], "diagnose")

    def test_duplicate_json_keys(self):
        with self.assertRaises(Invalid):
            decode(b'{"action":"update","action":"diagnose"}', 2048)

    def test_auth_and_no_secrets_in_response(self):
        self.assertTrue(authorized(self.config.token, ["Bearer " + "x" * 32]))
        self.assertFalse(authorized(self.config.token, ["Bearer x"]))
        self.assertFalse(authorized(self.config.token, ["Bearer " + "x" * 32] * 2))
        handler = make_handler(self.config, self.transport)
        code, data = http(handler, b"POST /v1/operations HTTP/1.0\r\n\r\n")
        self.assertEqual((code, data), (401, {"error": "UNAUTHORIZED"}))
        self.transport.assert_not_called()
        code, data = http(handler, b"GET /health HTTP/1.0\r\n\r\n")
        self.assertEqual((code, data), (200, {"status": "ok"}))
        self.transport.assert_not_called()

    def test_http_paths_and_framing(self):
        handler = make_handler(self.config, self.transport)
        body = encode(self.request)
        prefix = (b"POST /v1/operations HTTP/1.0\r\nAuthorization: Bearer " +
                  b"x" * 32 + b"\r\nContent-Type: application/json\r\n")
        valid = prefix + b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
        self.assertEqual(http(handler, valid), (202, self.response))
        self.transport.assert_called_once_with(self.config, self.envelope)
        self.transport.reset_mock()
        bad = prefix + b"Content-Length: 5\r\nContent-Length: 5\r\n\r\n{}"
        self.assertEqual(http(handler, bad)[0], 400)
        self.transport.assert_not_called()

    def test_malicious_remote_output_not_returned(self):
        for reply in ({**self.response, "log": "secret"},
                      {**self.response, "operation_id": "z" * 32},
                      {**self.response, "artifact_sha256": "f" * 64},
                      {"status": "SUCCEEDED"}):
            transport = Mock(return_value=encode(reply))
            code, data = perform(self.config, self.envelope, transport)
            self.assertEqual(code, 503)
            self.assertEqual(data["status"], "RECONCILE_REQUIRED")
            self.assertNotIn("log", data)
            transport.assert_called_once()
        transport = Mock(return_value=b"x" * (MAX_REPLY + 1))
        self.assertEqual(perform(self.config, self.envelope, transport)[0], 503)

    def test_success_requires_actual_identity_and_health(self):
        nominal = {**self.response, "status": "SUCCEEDED"}
        self.assertEqual(perform(self.config, self.envelope,
                                 Mock(return_value=encode(nominal)))[0], 503)
        confirmed = {**nominal, "observed_release_sha": self.request["release_sha"],
                     "health_ok": True}
        self.assertEqual(perform(self.config, self.envelope,
                                 Mock(return_value=encode(confirmed))), (200, confirmed))

    def test_loss_returns_reconcile_without_retry(self):
        transport = Mock(side_effect=Uncertain("private transport error"))
        status, data = perform(self.config, self.envelope, transport)
        self.assertEqual(status, 503)
        self.assertEqual(data["status"], "RECONCILE_REQUIRED")
        self.assertEqual(data["operation_id"], self.request["operation_id"])
        self.assertEqual(data["error_code"], "QUERY_SAME_OPERATION")
        transport.assert_called_once()

    def test_status_fixed_target(self):
        envelope = {"command": "status", "operation_id": "a" * 32, "target_id": "fixture"}
        missing = {"operation_id": "a" * 32, "target_id": "fixture", "status": "NOT_FOUND"}
        self.transport.return_value = encode(missing)
        handler = make_handler(self.config, self.transport)
        auth = b" HTTP/1.0\r\nAuthorization: Bearer " + b"x" * 32 + b"\r\n\r\n"
        self.assertEqual(http(handler, b"GET /v1/operations/" + b"a" * 32 + auth),
                         (404, missing))
        self.transport.assert_called_once_with(self.config, envelope)
        self.transport.reset_mock()
        self.assertEqual(http(handler, b"GET /v1/operations/" + b"a" * 32 +
                              b"?target=bad" + auth)[0], 404)
        self.transport.assert_not_called()

    def test_ssh_fixed_command_and_strict_host_key(self):
        argv = ssh_argv(self.config)
        self.assertEqual(argv[0], "/usr/bin/ssh")
        self.assertEqual(argv[-2:], ["deploy@fixture.invalid", "efhc-bridge-v1"])
        for item in ("StrictHostKeyChecking=yes", "BatchMode=yes", "IdentitiesOnly=yes",
                     "UserKnownHostsFile=/fixture/known_hosts", "IdentityAgent=none",
                     "ProxyCommand=none", "ClearAllForwardings=yes",
                     "UpdateHostKeys=no", "VerifyHostKeyDNS=no"):
            self.assertIn(item, argv)
        self.assertNotIn(self.config.token.decode(), argv)

    def test_ssh_child_does_not_inherit_bearer_or_agent(self):
        with patch.dict("os.environ", {"BRIDGE_BEARER_TOKEN": "pretend-secret",
                                       "SSH_AUTH_SOCK": "/fixture/agent", "HTTP_PROXY": "bad"}), \
             patch("bridge.control_plane.subprocess.Popen", side_effect=OSError("private")) as launch:
            with self.assertRaises(Uncertain):
                ssh_call(self.config, self.envelope)
        launch.assert_called_once()
        self.assertEqual(launch.call_args.kwargs["env"], {"PATH": "/usr/bin:/bin", "LANG": "C"})
        self.assertNotIn("shell", launch.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
