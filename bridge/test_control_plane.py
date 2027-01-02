"""Synthetic tests: no real SSH, provider, credentials, or network."""
from __future__ import annotations

import contextlib
import io
import json
import stat
import subprocess
import socket
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, mock_open, patch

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

    def test_numbered_readback_requires_semantic_identity(self):
        reply = {**self.request, "status": "SUCCEEDED",
                 "observed_release_sha": self.request["release_sha"],
                 "observed_version": "1.0.2",
                 "observed_release_id": "1.0.2.0006", "health_ok": True}
        self.assertEqual(control.validate_reply(reply, self.envelope), reply)
        for invalid in ("1.0.2.0000", "1.0.3.0006", "01.0.2.0006",
                        "1.0.2.6", "../0006"):
            with self.assertRaises(Invalid):
                control.validate_reply(dict(reply, observed_release_id=invalid), self.envelope)
        legacy = {k: v for k, v in reply.items() if k != "observed_release_id"}
        self.assertEqual(control.validate_reply(legacy, self.envelope), legacy)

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


class BootstrapCheckTest(unittest.TestCase):
    MATCH = "SHA256:" + "a" * 43
    OTHER = "SHA256:" + "b" * 43
    PRIVATE = (b"-----BEGIN OPENSSH PRIVATE KEY-----\n"
               b"synthetic-private-fixture\n-----END OPENSSH PRIVATE KEY-----\n")
    PUBLIC = b"ssh-rsa synthetic-public-fixture\n"

    def check(self, expected=None, *, error=None, raw=None):
        expected = expected or self.MATCH
        source = mock_open(read_data=self.PRIVATE if raw is None else raw)
        temporary = MagicMock()
        target = temporary.return_value.__enter__.return_value
        target.name = "/tmp/synthetic-bootstrap-key"
        target.fileno.return_value = 19
        result = Mock(stdout=self.PUBLIC)
        fp = Mock(stdout=("4096 " + self.MATCH + " fixture (RSA)\n").encode())
        with patch("pathlib.Path.open", source), \
             patch("bridge.control_plane.os.fstat",
                   return_value=Mock(st_mode=stat.S_IFREG | 0o400)), \
             patch("bridge.control_plane.tempfile.NamedTemporaryFile", temporary), \
             patch("bridge.control_plane.os.fchmod") as chmod, \
             patch("bridge.control_plane.subprocess.run",
                   side_effect=[error or result, fp]) as commands:
            marker = control.bootstrap_key_check(expected)
            self.assertEqual(source.call_args.args, ("rb",))
            temporary.assert_called_once()
            chmod.assert_called_once_with(19, 0o600)
            target.write.assert_called_once_with(
                self.PRIVATE if raw is None else raw.replace(b"\r\n", b"\n") +
                (b"" if raw.endswith(b"\n") else b"\n"))
            target.flush.assert_called_once()
            temporary.return_value.__exit__.assert_called_once()
            first = commands.call_args_list[0]
            self.assertEqual(first.args[0],
                             ["/usr/bin/ssh-keygen", "-y", "-P", "",
                              "-f", target.name])
            self.assertEqual(first.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(first.kwargs["stderr"], subprocess.DEVNULL)
            self.assertEqual(first.kwargs["timeout"], 5)
            self.assertEqual(first.kwargs["env"]["SSH_ASKPASS_REQUIRE"], "never")
            if error is None:
                self.assertEqual(commands.call_count, 2)
                second = commands.call_args_list[1]
                self.assertEqual(second.args[0],
                                 ["/usr/bin/ssh-keygen", "-lf", "-", "-E", "sha256"])
                self.assertEqual(second.kwargs["input"], self.PUBLIC)
            else:
                self.assertEqual(commands.call_count, 1)
            return marker

    def test_bootstrap_copy_match_mismatch_and_encrypted_key_failure(self):
        self.assertEqual(self.check(), "BRIDGE_BOOTSTRAP_KEY_MATCH")
        self.assertEqual(self.check(self.OTHER), "BRIDGE_BOOTSTRAP_KEY_MISMATCH")
        self.assertEqual(self.check(error=subprocess.CalledProcessError(1, ["fixture"])),
                         "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE KEYGEN_FAILED")
        self.assertEqual(self.check(error=subprocess.TimeoutExpired(["fixture"], 5)),
                         "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE INTERRUPTED_OR_ENCRYPTED")
        self.assertEqual(self.check(error=FileNotFoundError("private path")),
                         "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE KEYGEN_TOOL_MISSING")
        self.assertEqual(self.check(raw=self.PRIVATE.rstrip(b"\n").replace(b"\n", b"\r\n")),
                         "BRIDGE_BOOTSTRAP_KEY_MATCH")

    def test_invalid_expected_and_missing_secret_fail_closed(self):
        with patch("pathlib.Path.open") as source, \
             patch("bridge.control_plane.subprocess.run") as commands:
            with self.assertRaises(Invalid):
                control.bootstrap_key_check("invalid")
            source.assert_not_called()
            commands.assert_not_called()
        with patch("pathlib.Path.open", side_effect=FileNotFoundError("private path")), \
             patch("bridge.control_plane.subprocess.run") as commands:
            self.assertEqual(control.bootstrap_key_check(self.MATCH),
                             "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE FILE_MISSING")
            commands.assert_not_called()


    def test_bootstrap_safe_source_and_format_reasons(self):
        cases = (
            (b"", "EMPTY"),
            (b"x" * (64 * 1024 + 1), "TOO_LARGE"),
            (b"ssh-rsa fixture\n", "FORMAT_PUBLIC"),
            (b"-----BEGIN PUBLIC KEY-----\nfixture\n", "FORMAT_PUBLIC"),
            (b"unrecognized fixture\n", "FORMAT_UNKNOWN"),
            (b"-----BEGIN OPENSSH PRIVATE KEY-----\nfixture\n", "FORMAT_INCOMPLETE"),
            (b"-----BEGIN ENCRYPTED PRIVATE KEY-----\nfixture\n", "INTERRUPTED_OR_ENCRYPTED"),
        )
        for raw, reason in cases:
            with self.subTest(reason=reason), \
                 patch("pathlib.Path.open", mock_open(read_data=raw)), \
                 patch("bridge.control_plane.os.fstat",
                       return_value=Mock(st_mode=stat.S_IFREG | 0o400)), \
                 patch("bridge.control_plane.subprocess.run") as commands, \
                 patch("bridge.control_plane.tempfile.NamedTemporaryFile") as temp:
                self.assertEqual(control.bootstrap_key_check(self.MATCH),
                                 "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE " + reason)
                commands.assert_not_called()
                temp.assert_not_called()
        with patch("pathlib.Path.open", mock_open(read_data=self.PRIVATE)), \
             patch("bridge.control_plane.os.fstat",
                   return_value=Mock(st_mode=stat.S_IFIFO)), \
             patch("bridge.control_plane.subprocess.run") as commands:
            self.assertEqual(control.bootstrap_key_check(self.MATCH),
                             "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE NOT_REGULAR")
            commands.assert_not_called()

    def test_bootstrap_exact_fallback_only_on_missing_primary(self):
        source = mock_open(read_data=b"ssh-rsa fixture\n")
        primary = Path("/etc/secrets/efhc-bootstrap-key")
        native = Path("/opt/render/project/src/efhc-bootstrap-key")
        with patch.object(Path, "open", autospec=True,
                          side_effect=[FileNotFoundError(), source.return_value]) as read, \
             patch("bridge.control_plane.os.fstat",
                   return_value=Mock(st_mode=stat.S_IFREG | 0o400)), \
             patch("bridge.control_plane.subprocess.run") as commands:
            self.assertEqual(control.bootstrap_key_check(self.MATCH),
                             "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE FORMAT_PUBLIC")
            self.assertEqual([c.args for c in read.call_args_list],
                             [(primary, "rb"), (native, "rb")])
            commands.assert_not_called()
        with patch.object(Path, "open", autospec=True,
                          side_effect=PermissionError("private path")) as read:
            self.assertEqual(control.bootstrap_key_check(self.MATCH),
                             "BRIDGE_BOOTSTRAP_KEY_UNAVAILABLE FILE_READ_FAILED")
            self.assertEqual([c.args for c in read.call_args_list], [(primary, "rb")])

    def test_bootstrap_host_scan_only_unverified_fingerprint(self):
        candidate = Mock(stdout=b"192.0.2.1 ssh-ed25519 fixture\n")
        fp = Mock(stdout=("256 " + self.OTHER + " fixture (ED25519)\n").encode())
        with patch("bridge.control_plane.subprocess.run",
                   side_effect=[candidate, fp]) as commands:
            self.assertEqual(control.observed_host_fingerprint("192.0.2.1"), self.OTHER)
            self.assertEqual(commands.call_count, 2)
            scan = commands.call_args_list[0]
            self.assertEqual(scan.args[0],
                             ["/usr/bin/ssh-keyscan", "-t", "ed25519", "-T", "5",
                              "192.0.2.1"])
            self.assertEqual(scan.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(scan.kwargs["stderr"], subprocess.DEVNULL)
            self.assertEqual(scan.kwargs["timeout"], 6)
            self.assertEqual(commands.call_args_list[1].kwargs["input"],
                             b"ssh-ed25519 fixture\n")
        with patch("bridge.control_plane.subprocess.run") as commands:
            with self.assertRaises(Invalid):
                control.observed_host_fingerprint("fixture.invalid")
            commands.assert_not_called()

    def test_bootstrap_startup_marker_and_health_only(self):
        output = io.StringIO()
        environment = {"BRIDGE_MODE": "bootstrap-check",
                       "BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT": self.MATCH,
                       "BRIDGE_SSH_HOST": "192.0.2.1",
                       "BRIDGE_BOOTSTRAP_HOST_SCAN": "1"}
        with patch.dict("os.environ", environment, clear=True), \
             patch.object(control.Config, "from_env",
                          side_effect=AssertionError("bootstrap requested normal credentials")), \
             patch.object(control, "bootstrap_key_check",
                          return_value="BRIDGE_BOOTSTRAP_KEY_MATCH") as key, \
             patch.object(control, "observed_host_fingerprint",
                          return_value=self.OTHER) as scan, \
             patch.object(control.HTTPServer, "__init__", return_value=None) as listener, \
             patch.object(control.HTTPServer, "serve_forever") as serve, \
             patch.object(control.HTTPServer, "server_close"), \
             patch("socket.socket") as network, \
             patch("bridge.control_plane.subprocess.Popen") as spawn, \
             contextlib.redirect_stdout(output):
            try:
                control.main()
            except Invalid:
                self.fail("bootstrap-check mode not accepted")
            key.assert_called_once_with(self.MATCH)
            scan.assert_called_once_with("192.0.2.1")
            serve.assert_called_once()
            network.assert_not_called()
            spawn.assert_not_called()
            handler = listener.call_args.args[1]
            self.assertEqual(http(handler, b"GET /health HTTP/1.0\r\n\r\n"),
                             (200, {"status": "ok"}))
            self.assertEqual(http(handler, b"POST /operations HTTP/1.0\r\n\r\n")[0], 404)
            self.assertEqual(http(handler, b"POST /credentials HTTP/1.0\r\n\r\n")[0], 404)
            self.assertEqual(http(handler, b"GET /operations HTTP/1.0\r\n\r\n")[0], 404)
            key.assert_called_once()
            scan.assert_called_once()
            spawn.assert_not_called()
        self.assertEqual(output.getvalue(),
                         "BRIDGE_BOOTSTRAP_KEY_MATCH\n"
                         "BRIDGE_BOOTSTRAP_HOST_ED25519_UNVERIFIED " + self.OTHER + "\n")


class BootstrapDiagnoseTest(unittest.TestCase):
    PIN = BootstrapCheckTest.OTHER
    OWNER = BootstrapCheckTest.MATCH
    HOST = "192.0.2.1"

    def fixture(self, fingerprint=None):
        return ("\n".join((
            "os_id=ubuntu", "os_version=24.04", "hostname=fixture-vps",
            "cpu_count=5", "cpu_model=AMD EPYC 7742 64-Core Processor",
            "ram_bytes=8589934592", "filesystem_total_bytes=200000000000",
            "filesystem_available_bytes=180000000000", "root_disk_bytes=214748364800",
            "efhc_dir_present=0", "efhc_current_present=0", "docker_present=0",
            "host_fingerprint=" + (fingerprint or self.PIN),
        )) + "\n").encode("ascii")

    def test_diagnose_mode_startup_only(self):
        output = io.StringIO()
        env = {"BRIDGE_MODE": "bootstrap-diagnose",
               "BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT": self.OWNER,
               "BRIDGE_BOOTSTRAP_HOST_FINGERPRINT": self.PIN,
               "BRIDGE_SSH_HOST": self.HOST}
        with patch.dict("os.environ", env, clear=True), \
             patch.object(control.Config, "from_env",
                          side_effect=AssertionError("diagnostic loaded normal credentials")), \
             patch.object(control, "bootstrap_diagnose",
                          return_value=("BRIDGE_BOOTSTRAP_DIAGNOSE_PASS",
                                        {"os_id": "ubuntu"})) as diagnose, \
             patch.object(control.HTTPServer, "__init__", return_value=None) as listener, \
             patch.object(control.HTTPServer, "serve_forever"), \
             patch.object(control.HTTPServer, "server_close"), \
             contextlib.redirect_stdout(output):
            try:
                control.main()
            except Invalid:
                self.fail("bootstrap-diagnose mode not accepted")
            diagnose.assert_called_once_with(self.OWNER, self.HOST, self.PIN)
            handler = listener.call_args.args[1]
            self.assertEqual(http(handler, b"GET /health HTTP/1.0\r\n\r\n"),
                             (200, {"status": "ok"}))
            self.assertEqual(http(handler, b"POST /operations HTTP/1.0\r\n\r\n")[0], 404)
            self.assertEqual(http(handler, b"GET /operations HTTP/1.0\r\n\r\n")[0], 404)
            diagnose.assert_called_once()
        self.assertEqual(output.getvalue(),
                         'BRIDGE_BOOTSTRAP_DIAGNOSE_PASS {"os_id":"ubuntu"}\n')

    def test_pinned_diagnose_and_strict_ssh(self):
        identity = MagicMock()
        identity.return_value.__enter__.return_value = "/tmp/fixture-identity"
        known = MagicMock()
        target = known.return_value.__enter__.return_value
        target.name = "/tmp/fixture-known-hosts"
        target.fileno.return_value = 19
        with patch.object(control, "verified_bootstrap_identity", identity), \
             patch.object(control, "scan_host_key", return_value=(
                 self.PIN, b"ssh-ed25519 fixture\n")) as scan, \
             patch("bridge.control_plane.tempfile.NamedTemporaryFile", known), \
             patch("bridge.control_plane.os.fchmod") as chmod, \
             patch.object(control, "bootstrap_ssh_read", return_value=self.fixture()) as ssh:
            marker, data = control.bootstrap_diagnose(self.OWNER, self.HOST, self.PIN)
            self.assertEqual(marker, "BRIDGE_BOOTSTRAP_DIAGNOSE_PASS")
            self.assertEqual(data["cpu_count"], 5)
            self.assertEqual(data["root_disk_bytes"], 214748364800)
            self.assertEqual(data["host_fingerprint"], self.PIN)
            self.assertFalse(data["docker_present"])
            identity.assert_called_once_with(self.OWNER)
            scan.assert_called_once_with(self.HOST)
            chmod.assert_called_once_with(19, 0o600)
            target.write.assert_called_once_with(b"192.0.2.1 ssh-ed25519 fixture\n")
            known.return_value.__exit__.assert_called_once()
            identity.return_value.__exit__.assert_called_once()
            argv = ssh.call_args.args[0]
            self.assertEqual(argv[-2], "root@" + self.HOST)
            self.assertEqual(argv[-1], control.BOOTSTRAP_READ_COMMAND)
            for option in ("StrictHostKeyChecking=yes", "HostKeyAlgorithms=ssh-ed25519",
                           "UserKnownHostsFile=/tmp/fixture-known-hosts",
                           "GlobalKnownHostsFile=/dev/null", "BatchMode=yes",
                           "PasswordAuthentication=no", "KbdInteractiveAuthentication=no",
                           "IdentityAgent=none", "ForwardAgent=no", "ClearAllForwardings=yes",
                           "ConnectionAttempts=1", "RequestTTY=no"):
                self.assertIn(option, argv)
            self.assertIn("/tmp/fixture-identity", argv)

    def test_diagnose_mismatch_and_bad_output_fail_closed(self):
        identity = MagicMock()
        identity.return_value.__enter__.return_value = "/tmp/fixture-identity"
        with patch.object(control, "verified_bootstrap_identity", identity), \
             patch.object(control, "scan_host_key", return_value=(
                 self.OWNER, b"ssh-ed25519 fixture\n")), \
             patch.object(control, "bootstrap_ssh_read") as ssh:
            self.assertEqual(control.bootstrap_diagnose(self.OWNER, self.HOST, self.PIN),
                             ("BRIDGE_BOOTSTRAP_DIAGNOSE_FAILED HOST_PIN_MISMATCH", None))
            ssh.assert_not_called()
        for raw in (self.fixture() + b"secret=unexpected\n",
                    self.fixture().replace(b"cpu_count=5", b"cpu_count=bad"),
                    self.fixture().replace(b"hostname=fixture-vps", b"hostname=\x1b[1m")):
            with self.subTest(raw=raw):
                with self.assertRaises(Invalid):
                    control.validate_bootstrap_reply(raw)
        with patch.object(control, "verified_bootstrap_identity") as identity, \
             patch.object(control, "scan_host_key") as scan:
            with self.assertRaises(Invalid):
                control.bootstrap_diagnose(self.OWNER, self.HOST, "unverified")
            identity.assert_not_called()
            scan.assert_not_called()

    def test_bootstrap_ssh_output_limit_and_no_input(self):
        process = MagicMock()
        process.wait.return_value = 0
        process.poll.return_value = None
        process.stdout.fileno.return_value = 7
        with patch("bridge.control_plane.subprocess.Popen", return_value=process) as spawn, \
             patch("bridge.control_plane.selectors.DefaultSelector") as selector, \
             patch("bridge.control_plane.os.read", side_effect=[
                   b"x" * (control.MAX_REPLY + 1)]) as read:
            selector.return_value.__enter__.return_value.select.return_value = [True]
            with self.assertRaises(control.BootstrapSSHError):
                control.bootstrap_ssh_read(["/usr/bin/ssh", "synthetic"])
            read.assert_called_once()
            process.kill.assert_called_once()
            self.assertEqual(spawn.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(spawn.call_args.kwargs["stderr"], subprocess.DEVNULL)
            self.assertNotIn("shell", spawn.call_args.kwargs)
        for code, reason in ((255, "SSH_AUTH_OR_TRANSPORT_FAILED"),
                             (1, "SSH_REMOTE_DIAGNOSTIC_FAILED")):
            process = MagicMock()
            process.wait.return_value = code
            process.poll.return_value = code
            process.stdout.fileno.return_value = 7
            with self.subTest(code=code), \
                 patch("bridge.control_plane.subprocess.Popen", return_value=process), \
                 patch("bridge.control_plane.selectors.DefaultSelector") as selector, \
                 patch("bridge.control_plane.os.read", return_value=b""):
                selector.return_value.__enter__.return_value.select.return_value = [True]
                with self.assertRaisesRegex(control.BootstrapSSHError, reason):
                    control.bootstrap_ssh_read(["/usr/bin/ssh", "synthetic"])



class BootstrapPrepareTests(unittest.TestCase):
    OWNER = "SHA256:" + "A" * 43
    PIN = "SHA256:" + "B" * 43
    HOST = "192.0.2.1"

    def test_prepare_status_response_is_strict(self):
        for value in ("NOT_STARTED", "PENDING", "RUNNING", "FAILED",
                      "RECONCILE_REQUIRED", "SUCCEEDED 29.1.3 v2.41.0"):
            self.assertEqual(control.validate_prepare_reply((value + "\n").encode()), value)
        for raw in (b"", b"SUCCEEDED arbitrary secret\n", b"PENDING\nextra\n",
                    b"FAILED \x1b[1m\n", b"SUCCEEDED 1.2 v2.0\nanything\n"):
            with self.assertRaises(Invalid):
                control.validate_prepare_reply(raw)

    def test_prepare_reuses_pinned_identity_and_only_fixed_commands(self):
        identity = MagicMock()
        identity.return_value.__enter__.return_value = "/tmp/fixture-key"
        with patch.object(control, "verified_bootstrap_identity", identity), \
             patch.object(control, "scan_host_key", return_value=(
                 self.PIN, b"ssh-ed25519 fixture\n")), \
             patch.object(control, "bootstrap_ssh_read", return_value=b"PENDING\n") as ssh, \
             patch.object(control.tempfile, "NamedTemporaryFile") as tf, \
             patch.object(control.os, "fchmod"):
            tf.return_value.__enter__.return_value.name = "/tmp/fixture-hosts"
            for mode, expected in (
                    ("bootstrap-prepare", control.BOOTSTRAP_PREPARE_COMMAND),
                    ("bootstrap-prepare-status", control.BOOTSTRAP_PREPARE_STATUS_COMMAND)):
                self.assertEqual(control.bootstrap_prepare(self.OWNER, self.HOST, self.PIN, mode),
                                 "BRIDGE_BOOTSTRAP_PREPARE_STATUS PENDING")
                argv = ssh.call_args.args[0]
                self.assertEqual(argv[-1], expected)
                self.assertIn("StrictHostKeyChecking=yes", argv)
                self.assertIn("root@" + self.HOST, argv)
            with self.assertRaises(Invalid):
                control.bootstrap_prepare(self.OWNER, self.HOST, self.PIN, "arbitrary")
            self.assertEqual(ssh.call_count, 2)

    def test_prepare_mismatched_pin_prevents_any_remote_command(self):
        identity = MagicMock()
        with patch.object(control, "verified_bootstrap_identity", identity), \
             patch.object(control, "scan_host_key", return_value=(
                 self.OWNER, b"ssh-ed25519 fixture\n")), \
             patch.object(control, "bootstrap_ssh_read") as ssh:
            self.assertEqual(control.bootstrap_prepare(
                self.OWNER, self.HOST, self.PIN, "bootstrap-prepare"),
                "BRIDGE_BOOTSTRAP_PREPARE_FAILED HOST_PIN_MISMATCH")
            ssh.assert_not_called()

    def test_fixed_job_and_status_shell_parse(self):
        for body in (control._PREPARE_JOB, control._PREPARE_START,
                     control._PREPARE_COMMON + "\nread_state\n",
                     control.BOOTSTRAP_PREPARE_COMMAND,
                     control.BOOTSTRAP_PREPARE_STATUS_COMMAND):
            result = subprocess.run(["/bin/bash", "-n"], input=body, text=True,
                                    capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1591c34516128f9dbbcbe8a5578bfee15fa9fc0d", control._PREPARE_JOB)
        self.assertIn("sha256sum -c --strict", control._PREPARE_JOB)
        self.assertNotIn("--initialize-backup-key", control._PREPARE_JOB)
        self.assertIn("--expand-environment=no", control._PREPARE_START)
        self.assertNotIn("systemd-run", control.BOOTSTRAP_PREPARE_STATUS_COMMAND)


if __name__ == "__main__":
    unittest.main()
