"""Synthetic local tests. No SSH, VPS, network, credentials or real EFHC."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from bridge.vps_worker import CommandError, Config, ProtocolError, Worker, parse_command

TARGET = "test-node"
RELEASE = "a" * 40
OP = "1" * 32
OTHER = "2" * 32
FINGERPRINT = "F" * 40
PAYLOAD = b"synthetic SFX, not executable\n"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


def submit(op=OP, action="update", release=RELEASE, digest=DIGEST):
    request = {"operation_id": op, "target_id": TARGET, "action": action}
    if action != "diagnose":
        request.update(release_sha=release, artifact_sha256=digest)
    return {"command": "submit", "request": request}


def status(op=OP):
    return {"command": "status", "operation_id": op, "target_id": TARGET}


def inspect_text(sha=RELEASE, release_id="123.45"):
    return f"[EFHC] Внутренний пакет проверен: {release_id} ({sha}). Сервер не изменён.\n"


def status_text(sha=RELEASE, healthy=True, version="123.45", release_id=None):
    state = "healthy" if healthy else "unhealthy"
    suffix = f" RELEASE_ID={release_id}" if release_id is not None else ""
    return (
        f"[EFHC] VERSION={version}{suffix} SOURCE={sha}\n"
        "[EFHC] UPDATE=SUCCESS\n"
        f"db running {state}\n"
        "migrate exited \n"
        "backend running healthy\nscheduler running healthy\n"
        "frontend running healthy\nproxy running healthy\n"
    )


class Rig:
    def __init__(self, root):
        self.root = root
        self.state = root / "state"
        self.inbox = root / "inbox"
        self.release_home = root / "efhc"
        for folder in (self.state, self.inbox, self.release_home,
                       self.release_home / "releases", self.release_home / "bin"):
            folder.mkdir(mode=0o700)
        release = self.release_home / "releases" / "123.45"
        release.mkdir(mode=0o700)
        (release / "scripts").mkdir(mode=0o700)
        (release / "scripts" / "release").mkdir(mode=0o700)
        updater = release / "scripts" / "release" / "efhc-update"
        self.file(updater, b"# fixture\n", 0o700)
        (self.release_home / "current").symlink_to(release)
        (self.release_home / "bin" / "efhc-update").symlink_to(
            "../current/scripts/release/efhc-update"
        )
        self.verifier = root / "trusted_verifier.py"
        self.keyring = root / "trusted.gpg"
        self.env_file = root / "install.env"
        for file in (self.verifier, self.keyring, self.env_file):
            self.file(file, b"synthetic fixture\n")
        bundle = self.inbox / DIGEST
        bundle.mkdir(mode=0o700)
        self.artifact = bundle / "candidate.run"
        self.file(self.artifact, PAYLOAD)
        self.file(bundle / "candidate.run.sha256",
                  f"{DIGEST}  candidate.run\n".encode("ascii"))
        self.file(bundle / "candidate.run.sig", b"fixture detached signature\n")
        self.config = Config(
            target_id=TARGET, state_dir=self.state, inbox_dir=self.inbox,
            release_home=self.release_home, verifier=self.verifier,
            keyring=self.keyring, fingerprint=FINGERPRINT,
            install_env_file=self.env_file,
        )
        self.launches = []
        self.commands = []
        self.now = 1000.0
        self.inspected = inspect_text()
        self.readback = status_text()
        self.fail_apply = False
        self.fail_launch = False

    @staticmethod
    def file(path, content, mode=0o600):
        path.write_bytes(content)
        path.chmod(mode)

    def runner(self, argv, *, capture, timeout):
        self.commands.append((list(argv), capture, timeout))
        if "inspect" in argv:
            return self.inspected
        if argv[-1] in ("status", "diagnose"):
            return self.readback
        if "update" in argv or "apply" in argv:
            if self.fail_apply:
                raise CommandError("COMMAND_FAILED")
            return ""
        raise AssertionError("unexpected fixed command")

    def launcher(self, opid):
        self.launches.append(opid)
        if self.fail_launch:
            raise OSError("synthetic failure with intentionally hidden detail")

    def worker(self):
        return Worker(self.config, runner=self.runner, launcher=self.launcher,
                      clock=lambda: self.now)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rig = Rig(Path(self.tmp.name))

    def test_strict_protocol_and_bounds(self):
        valid = submit()
        self.assertEqual(parse_command(json.dumps(valid).encode()), valid)
        for raw in [
            b'{"command":"submit","command":"status"}',
            b'{}', b'[]', b'{"command":"rollback"}', b' ' * 4097,
            json.dumps({"command":"submit", "request":dict(valid["request"], action=[])}).encode(),
            json.dumps({"command":"status", "operation_id": "../x", "target_id":TARGET}).encode(),
            json.dumps({"command":"submit", "request":dict(valid["request"], path="/tmp/x")}).encode(),
            json.dumps({"command":"submit", "request":dict(submit(action="diagnose")["request"], release_sha=RELEASE)}).encode(),
            json.dumps({"command":"submit", "request":dict(valid["request"], target_id="bad;cmd")}).encode(),
        ]:
            with self.subTest(raw=raw[:100]), self.assertRaises(ProtocolError):
                parse_command(raw)
        self.assertEqual(parse_command(json.dumps(submit(action="diagnose")).encode()), submit(action="diagnose"))

    def test_durable_idempotency_and_conflicting_target(self):
        worker = self.rig.worker()
        first = worker.handle(submit())
        self.assertEqual(first["status"], "PENDING")
        self.assertEqual(first, self.rig.worker().handle(submit()))
        self.assertEqual(first, worker.handle(status()))
        self.assertEqual(self.rig.launches, [OP])
        with self.assertRaises(ProtocolError):
            worker.handle(submit(release="b" * 40))
        with self.assertRaises(ProtocolError):
            worker.handle(submit(OTHER))
        with self.assertRaises(ProtocolError):
            worker.handle({"command":"status", "operation_id":OP, "target_id":"wrong"})
        self.assertEqual(worker.handle(status(OTHER))["status"], "NOT_FOUND")

    def test_update_exact_invocation_and_readback(self):
        worker = self.rig.worker()
        worker.handle(submit())
        worker.run_local(OP)
        done = worker.handle(status())
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(done["release_sha"], RELEASE)
        self.assertEqual(done["artifact_sha256"], DIGEST)
        self.assertEqual(done["observed_release_sha"], RELEASE)
        self.assertEqual(done["observed_version"], "123.45")
        self.assertIs(done["health_ok"], True)
        self.assertEqual(len(self.rig.commands), 3)
        inspect_argv, apply_argv, readback_argv = [item[0] for item in self.rig.commands]
        self.assertIn("inspect", inspect_argv)
        self.assertEqual(apply_argv[:3], [str(self.rig.release_home / "bin" / "efhc-update"), "update", "--from"])
        for flag in ("--checksum", "--signature", "--keyring", "--fingerprint"):
            self.assertIn(flag, inspect_argv)
            self.assertIn(flag, apply_argv)
        self.assertNotIn("--env-file", apply_argv)
        self.assertEqual(readback_argv, [str(self.rig.release_home / "bin" / "efhc-update"), "status"])
        self.assertEqual(self.rig.worker().handle(submit()), done)
        self.rig.worker().run_local(OP)
        self.assertEqual(len(self.rig.commands), 3)

    def test_same_semver_numbered_release_requires_exact_signed_identity(self):
        self.rig.inspected = inspect_text(release_id="1.2.3.0006")
        self.rig.readback = status_text(version="1.2.3", release_id="1.2.3.0006")
        worker = self.rig.worker()
        first = worker.handle(submit())
        self.assertEqual(first["status"], "PENDING")
        worker.run_local(OP)
        done = self.rig.worker().handle(status())
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(done["observed_version"], "1.2.3")
        self.assertEqual(done["observed_release_id"], "1.2.3.0006")
        self.assertEqual(done["observed_release_sha"], RELEASE)
        self.assertEqual(done["artifact_sha256"], DIGEST)
        self.assertEqual(self.rig.worker().handle(submit()), done)
        self.rig.worker().run_local(OP)
        self.assertEqual(len(self.rig.commands), 3)

    def test_wrong_series_same_semver_cannot_confirm(self):
        self.rig.inspected = inspect_text(release_id="1.2.3.0006")
        self.rig.readback = status_text(version="1.2.3", release_id="1.2.3.0005")
        worker = self.rig.worker()
        worker.handle(submit())
        worker.run_local(OP)
        result = worker.handle(status())
        self.assertEqual(result["status"], "RECONCILE_REQUIRED")
        self.assertEqual(result["observed_release_id"], "1.2.3.0005")
        self.assertEqual(len(self.rig.commands), 3)

    def test_missing_series_cannot_confirm_numbered_signed_candidate(self):
        self.rig.inspected = inspect_text(release_id="1.2.3.0006")
        self.rig.readback = status_text(version="1.2.3")
        worker = self.rig.worker()
        worker.handle(submit())
        worker.run_local(OP)
        self.assertEqual(worker.handle(status())["status"], "RECONCILE_REQUIRED")

    def test_invalid_series_cannot_pass_inspect(self):
        self.rig.inspected = inspect_text(release_id="1.2.3.0000")
        worker = self.rig.worker()
        worker.handle(submit())
        worker.run_local(OP)
        self.assertEqual(worker.handle(status())["status"], "FAILED")
        self.assertEqual(len(self.rig.commands), 1)

    def test_explicit_legacy_identity_retains_existing_reply_shape(self):
        self.rig.inspected = inspect_text(release_id="1.2.3")
        self.rig.readback = status_text(version="1.2.3", release_id="1.2.3")
        worker = self.rig.worker()
        worker.handle(submit())
        worker.run_local(OP)
        done = worker.handle(status())
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(done["observed_version"], "1.2.3")
        self.assertNotIn("observed_release_id", done)

    def test_digest_or_release_mismatch_blocks_mutation(self):
        self.rig.artifact.write_bytes(b"changed bytes")
        worker = self.rig.worker()
        worker.handle(submit())
        worker.run_local(OP)
        self.assertEqual(worker.handle(status())["status"], "FAILED")
        self.assertEqual(self.rig.commands, [])
        self.rig.artifact.write_bytes(PAYLOAD)
        self.rig.inspected = inspect_text("b" * 40)
        worker.handle(submit(OTHER))
        worker.run_local(OTHER)
        self.assertEqual(worker.handle(status(OTHER))["status"], "FAILED")
        self.assertEqual(len(self.rig.commands), 1)

    def test_ambiguous_launch_and_apply_do_not_replay(self):
        self.rig.fail_launch = True
        worker = self.rig.worker()
        result = worker.handle(submit())
        self.assertEqual(result["status"], "RECONCILE_REQUIRED")
        self.assertEqual(worker.handle(submit()), result)
        worker.run_local(OP)
        self.assertEqual(self.rig.commands, [])
        with self.assertRaises(ProtocolError):
            worker.handle(submit(OTHER))

    def test_after_mutation_failure_requires_reconciliation(self):
        self.rig.fail_apply = True
        worker = self.rig.worker()
        worker.handle(submit())
        worker.run_local(OP)
        result = worker.handle(status())
        self.assertEqual(result["status"], "RECONCILE_REQUIRED")
        self.assertEqual(worker.handle(submit()), result)
        with self.assertRaises(ProtocolError):
            worker.handle(submit(OTHER))

    def test_exact_health_required_after_mutation(self):
        self.rig.readback = status_text("b" * 40)
        worker = self.rig.worker()
        worker.handle(submit())
        worker.run_local(OP)
        self.assertEqual(worker.handle(status())["status"], "RECONCILE_REQUIRED")

    def test_diagnose_readonly_unhealthy_result(self):
        self.rig.readback = status_text(healthy=False)
        worker = self.rig.worker()
        worker.handle(submit(action="diagnose"))
        worker.run_local(OP)
        result = worker.handle(status())
        self.assertEqual(result["status"], "SUCCEEDED")
        self.assertIs(result["health_ok"], False)
        self.assertNotIn("release_sha", result)
        self.assertEqual(len(self.rig.commands), 1)
        self.assertEqual(self.rig.commands[0][0][-1], "diagnose")

    def test_stale_pending_no_duplicate_execution(self):
        worker = self.rig.worker()
        worker.handle(submit())
        self.rig.now += 100000
        result = worker.handle(status())
        self.assertEqual(result["status"], "RECONCILE_REQUIRED")
        worker.run_local(OP)
        self.assertEqual(self.rig.commands, [])
        with self.assertRaises(ProtocolError):
            worker.handle(submit(OTHER))

    def test_artifact_symlink_rejected(self):
        content = self.rig.root / "different.run"
        self.rig.file(content, PAYLOAD)
        self.rig.artifact.unlink()
        self.rig.artifact.symlink_to(content)
        worker = self.rig.worker()
        worker.handle(submit())
        worker.run_local(OP)
        self.assertEqual(worker.handle(status())["status"], "FAILED")
        self.assertEqual(self.rig.commands, [])

    def test_lost_journal_refuses_replay(self):
        worker = self.rig.worker()
        worker.handle(submit())
        (self.rig.state / "state.json").unlink()
        with self.assertRaises(ProtocolError):
            worker.handle(submit())
        self.assertEqual(self.rig.launches, [OP])

    def test_first_install_uses_only_fixed_env(self):
        (self.rig.release_home / "current").unlink()
        calls = self.rig.runner

        def fresh_runner(argv, *, capture, timeout):
            result = calls(argv, capture=capture, timeout=timeout)
            if "apply" in argv:
                (self.rig.release_home / "current").symlink_to(
                    self.rig.release_home / "releases" / "123.45"
                )
            return result

        worker = Worker(self.rig.config, runner=fresh_runner,
                        launcher=self.rig.launcher, clock=lambda: self.rig.now)
        worker.handle(submit(action="install"))
        worker.run_local(OP)
        self.assertEqual(worker.handle(status())["status"], "SUCCEEDED")
        apply_argv = self.rig.commands[1][0]
        self.assertEqual(apply_argv[:4], ["/usr/bin/python3", "-I",
                                         str(self.rig.verifier), "apply"])
        self.assertEqual(apply_argv[-2:], ["--env-file", str(self.rig.env_file)])

    def test_install_refuses_existing_current(self):
        worker = self.rig.worker()
        worker.handle(submit(action="install"))
        worker.run_local(OP)
        self.assertEqual(worker.handle(status())["status"], "FAILED")
        self.assertEqual(self.rig.commands, [])

    def test_concurrent_distinct_operations_only_one_launch(self):
        barrier = Barrier(2)

        def attempt(opid):
            worker = self.rig.worker()
            barrier.wait(timeout=2)
            try:
                return worker.handle(submit(opid))["status"]
            except ProtocolError:
                return "REJECTED"

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(attempt, [OP, OTHER]))
        self.assertEqual(sorted(statuses), ["PENDING", "REJECTED"])
        self.assertEqual(len(self.rig.launches), 1)

    def test_interrupted_local_worker_never_replays_mutation(self):
        def interrupted(argv, *, capture, timeout):
            result = self.rig.runner(argv, capture=capture, timeout=timeout)
            if "update" in argv:
                raise KeyboardInterrupt
            return result
        worker = Worker(self.rig.config, runner=interrupted,
                        launcher=self.rig.launcher, clock=lambda: self.rig.now)
        worker.handle(submit())
        with self.assertRaises(KeyboardInterrupt):
            worker.run_local(OP)
        self.assertEqual(worker.handle(status())["status"], "RUNNING")
        count = len(self.rig.commands)
        worker.run_local(OP)
        self.assertEqual(len(self.rig.commands), count)
        self.rig.now += 100000
        self.assertEqual(worker.handle(status())["status"], "RECONCILE_REQUIRED")
        with self.assertRaises(ProtocolError):
            worker.handle(submit(OTHER))


if __name__ == "__main__":
    unittest.main()
