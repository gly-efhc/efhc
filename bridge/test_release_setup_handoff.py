"""Synthetic end-to-end transport/gateway state; no SSH, writes or SFX."""
import contextlib
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bridge.release_setup import vps_setup
from bridge.release_setup.setup import FIXTURE, InstallRequest
from bridge.release_setup.setup_handoff import PinnedSetupHandoff, SetupUnavailable
from bridge.release_setup.vps_setup import VPSSetup, SignedPreparation


class MockDurable:
    """Mock root-only storage; real filesystem durability is unqualified."""
    def __init__(self, metadata):
        self.root = Path("/fixture")
        self.claim = self.root / "claim"
        self.approval = self.root / "approval.json"
        self.exists = False
        self.data = {
            self.approval: {**metadata, "expires_at": 200, "approved": True}
        }

    def read(self, path, _uid):
        return dict(self.data[path])

    def write(self, parent, name, value):
        self.data[parent / name] = dict(value)

    def mkdir(self, path, **_):
        if path != self.claim or self.exists:
            raise FileExistsError
        self.exists = True


class FakeSigned:
    def __init__(self):
        self.is_ready = True
        self.ok = True
        self.count = 0

    def ready(self, _meta):
        return self.is_ready

    def prepare(self, _meta, values):
        self.count += 1
        if values != FIXTURE or not self.ok:
            raise RuntimeError("SYNTHETIC_SECRET")
        return "PREPARED"


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(target_id="fixture", release_sha="a" * 40,
                         artifact_sha256="b" * 64,
                         authorization_id="c" * 32)
        self.request = InstallRequest(self.meta["artifact_sha256"],
                                      self.meta["authorization_id"])
        self.fs = MockDurable(self.meta)
        self.signed = FakeSigned()
        self.clock = 100
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        start = self.stack.enter_context
        start(patch.object(vps_setup, "protect",
                           side_effect=lambda path, *_a, **_kw: Path(path)))
        start(patch.object(vps_setup, "read_document",
                           side_effect=self.fs.read))
        start(patch.object(vps_setup, "write_document",
                           side_effect=self.fs.write))
        start(patch.object(vps_setup, "sync_dir"))
        start(patch.object(vps_setup.os.path, "lexists",
                           side_effect=lambda path: path == self.fs.claim
                           and self.fs.exists))
        start(patch.object(Path, "mkdir", autospec=True,
                           side_effect=self.fs.mkdir))
        start(patch.object(vps_setup.os, "open", return_value=7))
        start(patch.object(vps_setup.os, "close"))
        start(patch.object(vps_setup.fcntl, "flock"))
        self.gateway = VPSSetup(directory=self.fs.root,
                                approval=self.fs.approval,
                                metadata=self.meta, signed=self.signed,
                                now=lambda: self.clock)
        self.commands = []
        self.adapter = PinnedSetupHandoff(
            SimpleNamespace(target_id="fixture"), self.transport,
            self.meta["release_sha"], self.request)

    def transport(self, _config, message):
        self.commands.append((message["command"], set(message)))
        raw = json.dumps(message).encode()
        output = self.gateway.dispatch(raw)
        for value in FIXTURE.values():
            self.assertNotIn(value.encode(), output)
        return output

    def call(self, claim):
        return self.adapter.handoff(claim, FIXTURE["domain"],
                                    FIXTURE["telegram"], FIXTURE["ton"])

    def test_readiness_claim_prepare_status_and_no_replay(self):
        self.assertTrue(self.adapter.readiness(self.request))
        claim = self.adapter.gate(self.request)
        self.assertIsNotNone(claim)
        self.assertEqual(self.call(claim), "accepted")
        self.assertEqual(self.adapter.status(claim.operation_id), "PREPARED")
        self.assertEqual(self.signed.count, 1)
        with self.assertRaises(SetupUnavailable):
            self.call(claim)
        self.assertFalse(self.adapter.readiness(self.request))
        for command, fields in self.commands:
            secrets = {"domain", "telegram", "ton"}
            self.assertEqual(fields & secrets,
                             secrets if command == "setup_prepare" else set())
        for stored in self.fs.data.values():
            self.assertFalse(any(k in stored for k in FIXTURE))

    def test_expired_or_denied_owner(self):
        self.clock = 201
        self.assertFalse(self.adapter.readiness(self.request))
        with self.assertRaises(SetupUnavailable):
            self.adapter.gate(self.request)
        self.assertEqual(self.signed.count, 0)

    def test_not_ready(self):
        self.signed.is_ready = False
        self.assertFalse(self.adapter.readiness(self.request))
        with self.assertRaises(SetupUnavailable):
            self.adapter.gate(self.request)

    def test_no_prepare_without_claim(self):
        bad = {"command": "setup_prepare", **self.meta, **FIXTURE,
               "operation_id": "d" * 32}
        self.assertEqual(json.loads(self.gateway.dispatch(json.dumps(
            bad).encode()))["status"], "RECONCILE_REQUIRED")
        self.assertEqual(self.signed.count, 0)

    def test_prepare_exception_no_secret_no_retry(self):
        claim = self.adapter.gate(self.request)
        self.signed.ok = False
        with self.assertRaisesRegex(SetupUnavailable, "SETUP_UNAVAILABLE"):
            self.call(claim)
        self.assertEqual(self.adapter.status(claim.operation_id),
                         "RECONCILE_REQUIRED")
        with self.assertRaises(SetupUnavailable):
            self.call(claim)
        self.assertEqual(self.signed.count, 1)

    def test_remote_rejects_replayed_claim(self):
        claim = self.adapter.gate(self.request)
        self.assertEqual(self.call(claim), "accepted")
        message = {"command": "setup_prepare", **self.meta,
                   "operation_id": claim.operation_id, **FIXTURE}
        self.assertEqual(json.loads(self.gateway.dispatch(json.dumps(
            message).encode()))["status"], "RECONCILE_REQUIRED")
        self.assertEqual(self.signed.count, 1)

    def test_rejects_unexpected_fields_and_mismatched_sha(self):
        for update in ({"release_sha": "f" * 40}, {"other": "value"},
                       {"command": "exec"}):
            message = {"command": "setup_readiness", **self.meta, **update}
            self.assertEqual(json.loads(self.gateway.dispatch(json.dumps(
                message).encode()))["status"], "RECONCILE_REQUIRED")
        self.assertEqual(self.signed.count, 0)

    def test_mismatched_response_refuses_gate(self):
        self.adapter.transport = lambda *_: json.dumps({
            **self.meta, "artifact_sha256": "f" * 64,
            "status": "CLAIMED", "operation_id": "d" * 32,
        }).encode()
        with self.assertRaises(SetupUnavailable):
            self.adapter.gate(self.request)
        self.assertEqual(self.signed.count, 0)

    def test_bad_input_consumes_durable_operation(self):
        claim = self.adapter.gate(self.request)
        message = {"command": "setup_prepare", **self.meta,
                   "operation_id": claim.operation_id, **FIXTURE,
                   "domain": "https://bad.invalid"}
        self.assertEqual(json.loads(self.gateway.dispatch(json.dumps(
            message).encode()))["status"], "RECONCILE_REQUIRED")
        self.assertEqual(self.adapter.status(claim.operation_id),
                         "RECONCILE_REQUIRED")
        self.assertEqual(self.signed.count, 0)

    def test_status_queries_are_readonly_after_expiry(self):
        claim = self.adapter.gate(self.request)
        self.clock = 201
        self.assertEqual(self.adapter.status(claim.operation_id), "CLAIMED")
        with self.assertRaises(SetupUnavailable):
            self.call(claim)
        self.assertEqual(self.signed.count, 0)


class FixedCanonicalPreparationTests(unittest.TestCase):
    def test_only_three_values_in_worker_stdin(self):
        instance = object.__new__(SignedPreparation)
        instance.target = Path("/fixture/release.env")
        instance.uid = 0
        calls = []
        @contextlib.contextmanager
        def extracted(_):
            yield Path("/fixture/verified-release")
        instance.verified_release = extracted
        instance.run = lambda argv, payload, timeout: calls.append(
            (argv, payload, timeout))
        with patch.object(vps_setup.os.path, "lexists", return_value=False), \
                patch.object(vps_setup, "protect"):
            self.assertEqual(instance.prepare({}, FIXTURE), "PREPARED")
        self.assertEqual(len(calls), 1)
        argv, payload, _ = calls[0]
        self.assertEqual(json.loads(payload), FIXTURE)
        self.assertIn("canonical.resolve_owner_bindings", argv[4])
        self.assertIn("canonical.prepare_environment", argv[4])
        self.assertIn("efhc_bot", argv[4])
        self.assertNotIn("--apply", argv)
        for value in FIXTURE.values():
            self.assertFalse(any(value in arg for arg in argv))


if __name__ == "__main__":
    unittest.main()
