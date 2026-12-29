"""PUBLIC-only contract tests: real Bridge units with a synthetic local target.

No target secrets, real SSH, systemd, external network or released SFX is used.
The synthetic verifier/installer records argv; it is not independent SFX proof.
"""
import hashlib
import io
from unittest.mock import Mock
import json
import tempfile
import unittest
from pathlib import Path

from bridge import control_plane as control
from bridge import vps_worker as vps


TARGET = "fixture"
TOKEN = b"synthetic-control-token-not-a-secret"
FP = "A" * 40
OLD_SHA = "1" * 40
NEXT_SHA = "2" * 40
BAD_SHA = "3" * 40


class SyntheticTarget:
    """An injected command runner that allows only the approved local tools."""
    def __init__(self, cfg):
        self.cfg = cfg
        self.calls = []
        self.release_sha = None
        self.version = None
        self.release_by_digest = {}
        self.fail_signature = False
        self.fail_health = False
        self.force_observed_sha = None

    def __call__(self, argv, *, capture, timeout):
        self.calls.append(list(argv))
        self.assert_safe(argv)
        parts = [str(item) for item in argv]
        if str(self.cfg.verifier) in parts:
            index = parts.index(str(self.cfg.verifier))
            assert parts[:index] == ["/usr/bin/python3", "-I"]
            action, artifact = parts[index + 1:index + 3]
            digest = hashlib.sha256(Path(artifact).read_bytes()).hexdigest()
            release, version = self.release_by_digest[digest]
            self.assert_verifier_bindings(parts, index + 3, artifact)
            if self.fail_signature:
                raise vps.CommandError("synthetic verifier rejected signature")
            if action == "inspect":
                return f"[EFHC] Внутренний пакет проверен: {version} ({release}). Сервер не изменён.\n"
            if action == "apply":
                assert parts[-2:] == ["--env-file", str(self.cfg.install_env_file)]
                self.install(release, version)
                return "synthetic install finished"
            raise AssertionError("unexpected verifier action")
        updater = str(self.cfg.release_home / "bin" / "efhc-update")
        if parts[0] == updater:
            if parts[1:] in (["status"], ["diagnose"]):
                return self.status()
            if parts[1:3] == ["update", "--from"]:
                artifact = parts[3]
                digest = hashlib.sha256(Path(artifact).read_bytes()).hexdigest()
                release, version = self.release_by_digest[digest]
                self.assert_verifier_bindings(parts, 4, artifact)
                self.install(release, version)
                return "synthetic update finished"
        raise AssertionError(f"Unexpected synthetic command: {argv!r}")

    def assert_safe(self, argv):
        assert isinstance(argv, list) and all(isinstance(arg, str) for arg in argv)
        assert all("\n" not in arg and "\x00" not in arg for arg in argv)

    def assert_verifier_bindings(self, parts, start, artifact):
        expected = [
            "--checksum", artifact + ".sha256",
            "--signature", artifact + ".sig",
            "--keyring", str(self.cfg.keyring),
            "--fingerprint", self.cfg.fingerprint,
        ]
        assert parts[start:start + len(expected)] == expected
        assert Path(artifact).resolve().is_relative_to(self.cfg.state_dir)
        assert Path(artifact).is_file()

    def install(self, release, version):
        home = self.cfg.release_home
        target = home / "releases" / version
        scripts = target / "scripts" / "release"
        scripts.mkdir(parents=True, mode=0o700)
        home.chmod(0o700)
        (home / "releases").chmod(0o700)
        target.chmod(0o700)
        (target / "scripts").chmod(0o700)
        updater = scripts / "efhc-update"
        updater.write_text("synthetic updater", encoding="utf-8")
        updater.chmod(0o700)
        (target / "VERSION").write_text(version + "\n", encoding="utf-8")
        pointer = home / "current"
        if pointer.is_symlink():
            pointer.unlink()
        pointer.symlink_to(target, target_is_directory=True)
        binary_dir = home / "bin"
        binary_dir.mkdir(mode=0o700, exist_ok=True)
        link = binary_dir / "efhc-update"
        if not link.is_symlink():
            link.symlink_to("../current/scripts/release/efhc-update")
        self.release_sha, self.version = release, version

    def status(self):
        release = self.force_observed_sha or self.release_sha
        assert release is not None
        health = "unhealthy" if self.fail_health else "healthy"
        return (
            f"[EFHC] VERSION={self.version} SOURCE={release}\n"
            "db running healthy\n"
            "migrate exited \n"
            f"backend running {health}\n"
            "scheduler running healthy\n"
            "frontend running healthy\n"
            "proxy running healthy\n"
        )


class BridgeContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.state = self.root / "state"
        self.inbox = self.root / "inbox"
        self.home = self.root / "release"
        for path in (self.state, self.inbox):
            path.mkdir(mode=0o700)
        self.verifier = self.root / "verifier.py"
        self.keyring = self.root / "trusted.gpg"
        self.env_file = self.root / "fixture.env"
        self.identity_file = self.root / "fixture.identity"
        self.known_hosts = self.root / "fixture.known_hosts"
        for path in (self.verifier, self.keyring, self.env_file, self.identity_file, self.known_hosts):
            path.write_text("synthetic-only", encoding="utf-8")
            path.chmod(0o600)
        self.worker_config = vps.Config(
            target_id=TARGET, state_dir=self.state, inbox_dir=self.inbox,
            release_home=self.home, verifier=self.verifier, keyring=self.keyring,
            fingerprint=FP, install_env_file=self.env_file,
        )
        self.config = control.Config(
            target_id=TARGET, token=TOKEN, host="fixture.invalid", user="fixture",
            port=22, identity_file=str(self.identity_file), known_hosts=str(self.known_hosts),
            timeout=20.0,
        )
        self.runner = SyntheticTarget(self.worker_config)
        self.launched = []
        self.now = 1000.0
        self.worker = vps.Worker(self.worker_config, runner=self.runner, launcher=self.launched.append,
                                 clock=lambda: self.now)
        self.transport_calls = []

    def transport(self, config, envelope):
        self.assertIs(config, self.config)
        self.transport_calls.append(envelope)
        try:
            command = vps.parse_command(json.dumps(envelope).encode())
            return json.dumps(self.worker.handle(command)).encode()
        except vps.ProtocolError as exc:
            # SSH gateway exits nonzero for rejected requests.
            raise control.Uncertain("synthetic gateway rejected request") from exc

    def submit(self, operation_id, action, release=None, digest=None):
        request = {"operation_id": operation_id, "target_id": TARGET, "action": action}
        if action != "diagnose":
            request.update(release_sha=release, artifact_sha256=digest)
        validated = control.validate_request(request, TARGET)
        return control.perform(self.config, {"command": "submit", "request": validated}, self.transport)

    def status(self, operation_id, transport=None):
        envelope = {"command": "status", "operation_id": operation_id, "target_id": TARGET}
        return control.perform(self.config, envelope, transport or self.transport)

    def fixture(self, release, version):
        payload = f"synthetic-fixture:{release}:{version}".encode()
        digest = hashlib.sha256(payload).hexdigest()
        folder = self.inbox / digest
        folder.mkdir(mode=0o700)
        artifact = folder / "candidate.run"
        artifact.write_bytes(payload)
        (folder / "candidate.run.sha256").write_text(f"{digest}  candidate.run\n", encoding="utf-8")
        (folder / "candidate.run.sig").write_text("synthetic-signature", encoding="utf-8")
        for item in folder.iterdir():
            item.chmod(0o600)
        self.runner.release_by_digest[digest] = (release, version)
        return digest

    def submit_and_run(self, operation_id, action, release=None, digest=None):
        code, pending = self.submit(operation_id, action, release, digest)
        self.assertEqual(code, 202, pending)
        self.assertIn(pending["status"], ("PENDING", "RUNNING"))
        # A new worker object represents reconnection after the controller has gone.
        detached = vps.Worker(self.worker_config, runner=self.runner, launcher=self.launched.append,
                   clock=lambda: self.now)
        detached.run_local(operation_id)
        code, result = self.status(operation_id)
        self.assertEqual(code, 200, result)
        return result

    def submit_denied(self, operation_id, action, release, digest):
        code, result = self.submit(operation_id, action, release, digest)
        if code == 202:
            vps.Worker(self.worker_config, runner=self.runner, launcher=self.launched.append,
                   clock=lambda: self.now).run_local(operation_id)
            code, result = self.status(operation_id)
        self.assertNotEqual(result.get("status"), "SUCCEEDED", result)
        return result

    def writes(self):
        return [argv for argv in self.runner.calls if "apply" in argv or "update" in argv]

    def test_install_update_diagnose_and_same_request_replay(self):
        first = self.fixture(OLD_SHA, "123.45")
        install_id = "a" * 32
        installed = self.submit_and_run(install_id, "install", OLD_SHA, first)
        self.assertEqual(installed["status"], "SUCCEEDED", installed)
        self.assertEqual(installed["observed_release_sha"], OLD_SHA)
        self.assertTrue(installed["health_ok"])
        self.assertEqual(self.launched, [install_id])
        self.assertEqual(len(self.writes()), 1)
        code, replay = self.submit(install_id, "install", OLD_SHA, first)
        self.assertEqual(code, 200, replay)
        self.assertEqual(replay["status"], "SUCCEEDED")
        self.assertEqual(self.launched, [install_id])
        self.assertEqual(len(self.writes()), 1)
        vps.Worker(self.worker_config, runner=self.runner, launcher=self.launched.append,
                   clock=lambda: self.now).run_local(install_id)
        self.assertEqual(len(self.writes()), 1)
        # Same ID and altered digest are not a second instruction.
        second = self.fixture(NEXT_SHA, "123.46")
        code, conflict = self.submit(install_id, "install", OLD_SHA, second)
        self.assertNotEqual(code, 202, conflict)
        self.assertEqual(self.launched, [install_id])
        self.assertEqual(len(self.writes()), 1)
        update_id = "b" * 32
        updated = self.submit_and_run(update_id, "update", NEXT_SHA, second)
        self.assertEqual(updated["status"], "SUCCEEDED", updated)
        self.assertEqual(updated["observed_release_sha"], NEXT_SHA)
        self.assertEqual(updated["observed_version"], "123.46")
        self.assertTrue(updated["health_ok"])
        self.assertEqual(len(self.writes()), 2)
        diagnosis_id = "c" * 32
        diagnosis = self.submit_and_run(diagnosis_id, "diagnose")
        self.assertEqual(diagnosis["status"], "SUCCEEDED", diagnosis)
        self.assertEqual(diagnosis["observed_release_sha"], NEXT_SHA)
        self.assertTrue(diagnosis["health_ok"])
        self.assertEqual(len(self.writes()), 2)
        self.assertEqual(self.launched, [install_id, update_id, diagnosis_id])

    def test_disconnect_reconciles_same_id_without_another_spawn(self):
        digest = self.fixture(OLD_SHA, "123.45")
        operation_id = "d" * 32
        request = {"operation_id": operation_id, "target_id": TARGET, "action": "install",
                   "release_sha": OLD_SHA, "artifact_sha256": digest}
        def drop_reply(config, envelope):
            self.transport(config, envelope)  # Worker accepted before connection loss.
            raise TimeoutError("synthetic connection loss")
        envelope = {"command": "submit", "request": request}
        code, result = control.perform(self.config, envelope, drop_reply)
        self.assertEqual(code, 503, result)
        self.assertEqual(result["status"], "RECONCILE_REQUIRED")
        self.assertEqual(self.launched, [operation_id])
        self.assertFalse(self.writes())
        code, status = self.status(operation_id)
        self.assertEqual(code, 202, status)
        self.assertIn(status["status"], ("PENDING", "RUNNING"))
        self.assertEqual(self.launched, [operation_id])
        vps.Worker(self.worker_config, runner=self.runner, launcher=self.launched.append,
                   clock=lambda: self.now).run_local(operation_id)
        code, result = self.status(operation_id)
        self.assertEqual(code, 200, result)
        self.assertEqual(result["status"], "SUCCEEDED")
        self.assertEqual(result["observed_release_sha"], OLD_SHA)
        self.assertEqual(len(self.writes()), 1)
        self.assertEqual(self.launched, [operation_id])

    def test_expired_pending_never_relaunches_or_unlocks_target(self):
        digest = self.fixture(OLD_SHA, "123.45")
        operation_id = "9" * 32
        code, pending = self.submit(operation_id, "install", OLD_SHA, digest)
        self.assertEqual(code, 202, pending)
        self.now += vps.PENDING_TIMEOUT + 1
        code, result = self.status(operation_id)
        self.assertEqual(code, 200, result)
        self.assertEqual(result["status"], "RECONCILE_REQUIRED")
        self.assertEqual(result["error_code"], "WORKER_INTERRUPTED")
        code, replay = self.submit(operation_id, "install", OLD_SHA, digest)
        self.assertEqual(code, 200, replay)
        self.assertEqual(replay["status"], "RECONCILE_REQUIRED")
        code, other = self.submit("0" * 31 + "1", "install", OLD_SHA, digest)
        self.assertEqual(code, 503, other)
        self.worker.run_local(operation_id)
        self.assertEqual(self.launched, [operation_id])
        self.assertFalse(self.runner.calls)

    def test_target_exclusion_and_write_lock(self):
        digest = self.fixture(OLD_SHA, "123.45")
        first_id, other_id = "e" * 32, "f" * 32
        request = {"operation_id": first_id, "target_id": "elsewhere", "action": "install",
                   "release_sha": OLD_SHA, "artifact_sha256": digest}
        with self.assertRaises(control.Invalid):
            control.validate_request(request, TARGET)
        code, result = self.submit(first_id, "install", OLD_SHA, digest)
        self.assertEqual(code, 202, result)
        code, result = self.submit(other_id, "install", OLD_SHA, digest)
        self.assertNotEqual(code, 202, result)
        self.assertEqual(self.launched, [first_id])
        self.assertFalse(self.writes())

    def test_wrong_digest_and_signature_are_not_applied(self):
        digest = self.fixture(OLD_SHA, "123.45")
        artifact = self.inbox / digest / "candidate.run"
        artifact.write_bytes(b"tampered-synthetic-fixture")
        result = self.submit_denied("4" * 32, "install", OLD_SHA, digest)
        self.assertNotEqual(result.get("status"), "SUCCEEDED", result)
        self.assertFalse(self.writes())
        # A valid file digest is insufficient when independent trust rejects it.
        other = self.fixture(NEXT_SHA, "123.46")
        self.runner.fail_signature = True
        result = self.submit_denied("5" * 32, "install", NEXT_SHA, other)
        self.assertNotEqual(result["status"], "SUCCEEDED", result)
        self.assertFalse(self.writes())

    def test_symlink_inbox_and_unapproved_command_are_denied(self):
        digest = self.fixture(OLD_SHA, "123.45")
        artifact = self.inbox / digest / "candidate.run"
        outside = self.root / "outside.run"
        outside.write_bytes(artifact.read_bytes())
        outside.chmod(0o600)
        artifact.unlink()
        artifact.symlink_to(outside)
        result = self.submit_denied("8" * 32, "install", OLD_SHA, digest)
        self.assertNotEqual(result["status"], "SUCCEEDED", result)
        self.assertFalse(self.writes())
        with self.assertRaises(vps.ProtocolError):
            vps.parse_command(json.dumps({"command": "execute", "argv": ["shell"]}).encode())
        self.assertFalse(self.writes())

    def test_readback_mismatch_never_reports_success(self):
        digest = self.fixture(OLD_SHA, "123.45")
        self.runner.force_observed_sha = BAD_SHA
        result = self.submit_denied("6" * 32, "install", OLD_SHA, digest)
        self.assertNotEqual(result["status"], "SUCCEEDED", result)
        self.assertEqual(len(self.writes()), 1)
        self.assertEqual(self.launched, ["6" * 32])
        # A forged or mismatched successful readback is rejected by control too.
        def wrong_readback(config, envelope):
            return json.dumps({
                "operation_id": envelope["operation_id"], "target_id": TARGET,
                "action": "install", "status": "SUCCEEDED", "release_sha": OLD_SHA,
                "artifact_sha256": digest, "observed_release_sha": BAD_SHA,
                "observed_version": "123.45", "health_ok": True,
            }).encode()
        code, result = self.status("6" * 32, wrong_readback)
        self.assertEqual(code, 503, result)
        self.assertEqual(result["status"], "RECONCILE_REQUIRED")
        self.assertEqual(len(self.writes()), 1)

    def test_bad_auth_path_and_argv(self):
        self.assertFalse(control.authorized(TOKEN, []))
        self.assertFalse(control.authorized(TOKEN, ["Bearer wrong"]))
        self.assertFalse(control.authorized(TOKEN, ["Bearer " + TOKEN.decode()] * 2))
        self.assertTrue(control.authorized(TOKEN, ["Bearer " + TOKEN.decode()]))
        argv = control.ssh_argv(self.config)
        self.assertIn("StrictHostKeyChecking=yes", argv)
        self.assertIn(str(self.known_hosts), " ".join(argv))
        self.assertIn(str(self.identity_file), argv)
        self.assertNotIn(TOKEN.decode(), " ".join(argv))
        for action in ("rollback", "reboot", "bash", "diagnose; reboot"):
            with self.subTest(action=action), self.assertRaises(control.Invalid):
                control.validate_request({"operation_id": "7" * 32,
                    "target_id": TARGET, "action": action}, TARGET)
        # Exercise the actual request handler with an in-memory socket seam.
        class MemorySocket:
            def __init__(self, raw):
                self.raw = raw
                self.response = bytearray()
            def makefile(self, mode, *args):
                assert mode == "rb"
                return io.BytesIO(self.raw)
            def settimeout(self, _):
                pass
            def sendall(self, data):
                self.response.extend(data)

        handler = control.make_handler(self.config, transport=self.transport)
        def exchange(path, authorization):
            body = json.dumps({"operation_id": "7" * 32, "target_id": TARGET,
                               "action": "diagnose"}).encode()
            raw = (
                f"POST {path} HTTP/1.1\r\nHost: fixture.invalid\r\n"
                f"Authorization: {authorization}\r\nContent-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
            ).encode() + body
            socket = MemorySocket(raw)
            handler(socket, ("127.0.0.1", 12345), Mock())
            return bytes(socket.response)
        wrong_auth = exchange("/v1/operations", "Bearer wrong")
        self.assertIn(b" 401 ", wrong_auth.split(b"\r\n", 1)[0])
        wrong_path = exchange("/other", "Bearer " + TOKEN.decode())
        self.assertIn(b" 404 ", wrong_path.split(b"\r\n", 1)[0])
        self.assertFalse(self.transport_calls)
        self.assertFalse(self.launched)
        self.assertFalse(self.runner.calls)


if __name__ == "__main__":
    unittest.main()
