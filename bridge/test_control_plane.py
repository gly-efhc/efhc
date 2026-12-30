"""Synthetic tests: no real SSH, provider, credentials, or network."""
from __future__ import annotations

import contextlib
import io
import json
import socket
import unittest
from unittest.mock import Mock, patch

from bridge import control_plane as control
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
        code, data = http(handler, b"POST /operations HTTP/1.0\r\n\r\n")
        self.assertEqual((code, data), (401, {"error": "UNAUTHORIZED"}))
        self.transport.assert_not_called()
        code, data = http(handler, b"GET /health HTTP/1.0\r\n\r\n")
        self.assertEqual((code, data), (200, {"status": "ok"}))
        self.transport.assert_not_called()

    def test_http_paths_and_framing(self):
        handler = make_handler(self.config, self.transport)
        body = encode(self.request)
        prefix = (b"POST /operations HTTP/1.0\r\nAuthorization: Bearer " +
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
        self.assertEqual(http(handler, b"GET /operations/" + b"a" * 32 + auth),
                         (404, missing))
        self.transport.assert_called_once_with(self.config, envelope)
        self.transport.reset_mock()
        self.assertEqual(http(handler, b"GET /operations/" + b"a" * 32 +
                              b"?target=bad" + auth)[0], 404)
        self.transport.assert_not_called()

    def test_ssh_fixed_command_and_strict_host_key(self):
        argv = ssh_argv(self.config)
        self.assertEqual(argv[0], "/usr/bin/ssh")
        self.assertEqual(argv[-2:], ["deploy@fixture.invalid", "efhc-bridge-gateway"])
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


class PreflightTest(unittest.TestCase):
    def start(self, banner=b"SSH-2.0-fixture\r\n", *, connect_error=None,
              read_error=None):
        output = io.StringIO()
        environment = {"BRIDGE_MODE": "preflight", "BRIDGE_SSH_HOST": "192.0.2.1",
                       "BRIDGE_SSH_PORT": "2222", "PORT": "10000"}
        with patch.dict("os.environ", environment, clear=True), \
             patch.object(control.Config, "from_env",
                          side_effect=AssertionError("preflight requested credentials")) as config, \
             patch.object(control.HTTPServer, "__init__", return_value=None) as listener, \
             patch.object(control.HTTPServer, "serve_forever") as serve, \
             patch.object(control.HTTPServer, "server_close"), \
             patch("socket.socket") as factory, \
             patch("bridge.control_plane.subprocess.Popen") as spawn, \
             contextlib.redirect_stdout(output):
            connection = factory.return_value.__enter__.return_value
            connection.connect.side_effect = connect_error
            connection.recv.side_effect = read_error
            connection.recv.return_value = banner
            control.main()
            config.assert_not_called()
            spawn.assert_not_called()
            serve.assert_called_once()
            listener.assert_called_once()
            factory.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
            connection.connect.assert_called_once_with(("192.0.2.1", 22))
            connection.send.assert_not_called()
            connection.sendall.assert_not_called()
            self.assertTrue(connection.settimeout.called)
            if connect_error is None:
                connection.recv.assert_called_once_with(255)
            else:
                connection.recv.assert_not_called()
            return output.getvalue(), listener.call_args.args[1]

    def test_preflight_reachable_and_route_isolation(self):
        output, handler = self.start()
        self.assertEqual(output, "BRIDGE_PREFLIGHT_SSH_REACHABLE\n")
        self.assertEqual(http(handler, b"GET /health HTTP/1.0\r\n\r\n"),
                         (200, {"status": "ok"}))
        requests = (
            b"GET /health?host=fixture.invalid HTTP/1.0\r\n\r\n",
            b"GET /operations/" + b"a" * 32 + b" HTTP/1.0\r\n\r\n",
            b"POST /operations HTTP/1.0\r\nAuthorization: Bearer " + b"x" * 32 +
            b"\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}",
            b"POST /health HTTP/1.0\r\n\r\n",
            b"PUT /health HTTP/1.0\r\n\r\n",
        )
        with patch("socket.socket", side_effect=AssertionError("request probed network")), \
             patch("bridge.control_plane.subprocess.Popen",
                   side_effect=AssertionError("request launched command")):
            for request in requests:
                with self.subTest(request=request):
                    code, data = http(handler, request)
                    self.assertGreaterEqual(code, 400)
                    self.assertEqual(set(data), {"error"})

    def test_preflight_unreachable_and_safe_logs(self):
        for kwargs in ({"connect_error": OSError("private target")},
                       {"read_error": TimeoutError("private target")},
                       {"banner": b"HTTP/1.1 200 OK\r\n"},
                       {"banner": b"SSH-2.0-incomplete"}, {"banner": b""}):
            with self.subTest(kwargs=kwargs):
                output, handler = self.start(**kwargs)
                self.assertEqual(output, "BRIDGE_PREFLIGHT_SSH_UNREACHABLE\n")
                self.assertEqual(http(handler, b"GET /health HTTP/1.0\r\n\r\n"),
                                 (200, {"status": "ok"}))

    def test_invalid_mode_and_target_fail_before_network(self):
        cases = ({"BRIDGE_MODE": "other", "BRIDGE_SSH_HOST": "192.0.2.1"},
                 {"BRIDGE_MODE": "preflight", "BRIDGE_SSH_HOST": "fixture.invalid"},
                 {"BRIDGE_MODE": "preflight"})
        for environment in cases:
            with self.subTest(environment=environment), \
                 patch.dict("os.environ", environment, clear=True), \
                 patch.object(control.Config, "from_env") as config, \
                 patch("socket.socket") as network, \
                 patch.object(control.HTTPServer, "__init__", return_value=None) as listener:
                with self.assertRaises(Invalid):
                    control.main()
                config.assert_not_called()
                network.assert_not_called()
                listener.assert_not_called()

    def test_default_normal_mode_requires_original_configuration(self):
        with patch.dict("os.environ", {}, clear=True), \
             patch.object(control.Config, "from_env", side_effect=Invalid("missing")) as config, \
             patch("socket.socket") as network:
            with self.assertRaises(Invalid):
                control.main()
            config.assert_called_once_with()
            network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
