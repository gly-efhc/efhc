"""Offline contract for the dormant host Drive worker. No real Google calls."""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlsplit

import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/release"))
from backup_drive_contract import (  # noqa: E402
    BackupDriveWorker, DriveError, OAuthClient, SealedArtifact,
)


class MemoryStore:
    def __init__(self):
        self.state = {}

    def load(self):
        import copy
        return copy.deepcopy(self.state)

    def save(self, state):
        import copy
        self.state = copy.deepcopy(state)


class Provider:
    def __init__(self):
        self.exchange_count = 0
        self.ids = 0
        self.remote = {}
        self.folder = None
        self.fail = False
        self.revoked = False
        self.identity = {"email": "owner@example.invalid", "permission_id": "owner-id"}

    def exchange(self, client, code, verifier):
        assert code == "fixture-code" and len(verifier) >= 43
        self.exchange_count += 1
        return "access-fixture", "refresh-fixture"

    def refresh(self, client, refresh):
        assert refresh == "refresh-fixture"
        return "access-fixture", refresh

    def account(self, access):
        return self.identity.copy()

    def new_id(self, access):
        self.ids += 1
        return f"fixed-id-{self.ids}"

    def ensure_folder(self, access, file_id, account):
        assert account == self.identity
        assert self.folder in {None, file_id}
        self.folder = file_id

    def ensure_file(self, access, file_id, folder, account, name, stream, size, checksum):
        assert folder == self.folder and account == self.identity
        data = stream.read()
        assert len(data) == size and hashlib.sha256(data).hexdigest() == checksum
        previous = self.remote.get(file_id)
        value = (name, size, checksum, data)
        assert previous in {None, value}
        self.remote[file_id] = value
        if self.fail:
            raise DriveError("DRIVE_RETRY_REQUIRED")

    def revoke(self, refresh):
        assert refresh == "refresh-fixture"
        self.revoked = True


CLIENT = OAuthClient("fixture-client", "fixture-secret",
                     "https://example.invalid/api/backup-drive/oauth-callback")


def authorize(worker, owner="owner"):
    authorization = worker.start(owner)
    query = parse_qs(urlsplit(authorization).query)
    assert urlsplit(authorization).netloc == "accounts.google.com"
    assert query["scope"] == ["https://www.googleapis.com/auth/drive.file"]
    assert query["access_type"] == ["offline"]
    assert query["code_challenge_method"] == ["S256"]
    assert "client_secret" not in authorization
    return query["state"][0]


class BackupDriveTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tmp_path = Path(directory.name)

    def test_owner_confirmation_and_state_consumed_before_exchange(self):
        store, provider = MemoryStore(), Provider()
        now = [100.0]
        worker = BackupDriveWorker(CLIENT, store, provider, "owner", clock=lambda: now[0])
        with self.assertRaises(DriveError):
            worker.start("other")
        state = authorize(worker)
        assert state not in str(store.state)
        with self.assertRaises(DriveError):
            worker.callback("wrong", "fixture-code")
        worker.callback(state, "fixture-code")
        assert provider.exchange_count == 1
        assert worker.status("owner")["state"] == "awaiting_confirmation"
        assert "refresh-fixture" not in str(worker.status("owner"))
        assert provider.folder is None
        with self.assertRaises(DriveError):
            worker.callback(state, "fixture-code")
        with self.assertRaises(DriveError):
            worker.confirm("other", worker.status("owner")["confirmation_id"])
        with self.assertRaises(DriveError):
            worker.confirm("owner", "stale-confirmation")
        worker.confirm("owner", worker.status("owner")["confirmation_id"])
        assert provider.folder is not None and worker.status("owner")["state"] == "connected"


    def test_expired_state_and_account_change_block_upload(self):
        store, provider = MemoryStore(), Provider()
        now = [100.0]
        worker = BackupDriveWorker(CLIENT, store, provider, "owner", clock=lambda: now[0])
        state = authorize(worker)
        now[0] += 601
        with self.assertRaises(DriveError):
            worker.callback(state, "fixture-code")
        assert provider.exchange_count == 0
        state = authorize(worker)
        worker.callback(state, "fixture-code")
        provider.identity["permission_id"] = "wrong"
        with self.assertRaises(DriveError):
            worker.confirm("owner", worker.status("owner")["confirmation_id"])
        assert provider.folder is None


    def test_exact_encrypted_copy_sidecar_and_ambiguous_retry_no_duplicate(self):
        store, provider = MemoryStore(), Provider()
        worker = BackupDriveWorker(CLIENT, store, provider, "owner")
        state = authorize(worker)
        worker.callback(state, "fixture-code")
        worker.confirm("owner", worker.status("owner")["confirmation_id"])
        payload = b"synthetic opaque encrypted bytes only"
        sha = hashlib.sha256(payload).hexdigest()
        item = SealedArtifact("efhc-recovery-20270102T010203Z-TEST.tar.gz.enc", len(payload), sha)
        with self.assertRaises(DriveError):
            worker.upload(item, io.BytesIO(b"wrong"))
        assert not provider.remote
        provider.fail = True
        with self.assertRaises(DriveError):
            worker.upload(item, io.BytesIO(payload))
        assert len(provider.remote) == 1
        before = provider.ids
        provider.fail = False
        # Same encrypted persistent state reloaded after interruption.
        worker = BackupDriveWorker(CLIENT, store, provider, "owner")
        worker.upload(item, io.BytesIO(payload))
        assert provider.ids == before and len(provider.remote) == 2
        assert {v[0] for v in provider.remote.values()} == {item.name, item.name + ".sha256"}
        assert (sha + "  " + item.name + "\n").encode("ascii") in {v[3] for v in provider.remote.values()}
        assert worker.status("owner")["saved_copies"] == 1
        worker.upload(item, io.BytesIO(payload))
        assert provider.ids == before and len(provider.remote) == 2
        worker.disconnect("owner")
        assert provider.revoked and len(provider.remote) == 2
        assert worker.status("owner")["state"] == "disconnected"

    def test_fixed_google_transport_resumable_and_owner_acl(self):
        from backup_drive_google import GoogleDriveProvider

        data = b"synthetic opaque ciphertext"
        checksum = hashlib.sha256(data).hexdigest()
        requests = []
        file_meta = {"id": "data-id", "name": "sealed.enc", "mimeType": "application/octet-stream",
                     "trashed": False, "parents": ["folder-id"], "size": str(len(data)),
                     "sha256Checksum": checksum}
        remote = [False]

        def response(status, body, headers=None):
            import json
            return status, headers or {}, json.dumps(body).encode()

        def transport(host, method, path, headers, body):
            assert host == "www.googleapis.com"
            assert headers["Authorization"] == "Bearer fixture"
            requests.append((method, path))
            if method == "GET" and "/permissions?" in path:
                return response(200, {"permissions": [{"id": "owner-id", "type": "user", "role": "owner"}]})
            if method == "GET":
                return response(200, file_meta) if remote[0] else response(404, {})
            if method == "POST":
                return response(200, {}, {"location": "https://www.googleapis.com" + path.split("?")[0] + "?upload_id=synthetic"})
            assert method == "PUT" and body == data
            assert headers["Content-Range"] == f"bytes 0-{len(data)-1}/{len(data)}"
            remote[0] = True
            return response(200, file_meta)

        provider = GoogleDriveProvider(transport)
        account = {"email": "owner@example.invalid", "permission_id": "owner-id"}
        provider.ensure_file("fixture", "data-id", "folder-id", account, "sealed.enc",
                             io.BytesIO(data), len(data), checksum)
        assert [x[0] for x in requests] == ["GET", "POST", "PUT", "GET", "GET"]
        requests.clear()
        provider.ensure_file("fixture", "data-id", "folder-id", account, "sealed.enc",
                             io.BytesIO(data), len(data), checksum)
        assert [x[0] for x in requests] == ["GET", "GET"]
        file_meta["sha256Checksum"] = "0" * 64
        with self.assertRaisesRegex(DriveError, "DRIVE_ARTIFACT_UNPROVEN"):
            provider.ensure_file("fixture", "data-id", "folder-id", account, "sealed.enc",
                                 io.BytesIO(data), len(data), checksum)


    def test_provider_rejects_redirect_and_shared_folder(self):
        from backup_drive_google import GoogleDriveProvider

        def malicious(host, method, path, headers, body):
            assert host == "www.googleapis.com"
            if method == "GET":
                return 404, {}, b"{}"
            assert method == "POST"
            return 200, {"location": "https://evil.invalid/upload"}, b"{}"
        account = {"email": "owner@example.invalid", "permission_id": "owner-id"}
        with self.assertRaisesRegex(DriveError, "DRIVE_DESTINATION_REJECTED"):
            GoogleDriveProvider(malicious).ensure_file(
                "fixture", "data-id", "folder-id", account, "sealed.enc", io.BytesIO(b"x"),
                1, hashlib.sha256(b"x").hexdigest(),
            )

        def shared(host, method, path, headers, body):
            if "/permissions?" in path:
                return 200, {}, b'{"permissions":[{"id":"owner-id","type":"user","role":"owner"},{"id":"other","type":"anyone","role":"reader"}]}'
            return 200, {}, b'{"id":"folder-id","name":"EFHC encrypted backups","mimeType":"application/vnd.google-apps.folder","trashed":false}'
        with self.assertRaisesRegex(DriveError, "DRIVE_FOLDER_NOT_PRIVATE"):
            GoogleDriveProvider(shared).ensure_folder("fixture", "folder-id", account)

    def test_gpg_encrypted_state_and_private_mode(self):
        from backup_drive_contract import EncryptedStateStore

        directory = self.tmp_path / "drive"
        directory.mkdir(mode=0o700)
        key = self.tmp_path / "drive.key"
        key.write_bytes(b"0123456789abcdef" * 4 + b"\n")
        key.chmod(0o600)
        state = EncryptedStateStore(directory, key)
        assert state.load() == {}
        state.save({"refresh": "synthetic-test-refresh"})
        assert b"synthetic-test-refresh" not in (directory / "oauth-state.gpg").read_bytes()
        assert (directory / "oauth-state.gpg").stat().st_mode & 0o077 == 0
        assert state.load() == {"refresh": "synthetic-test-refresh"}
        key.write_bytes(b"0123456789abcdef" * 2 + b"\n" + b"0123456789abcdef" * 2)
        with self.assertRaisesRegex(DriveError, "DRIVE_STATE_KEY_INVALID"):
            EncryptedStateStore(directory, key)
        key.write_bytes(b"0123456789abcdef" * 4)
        with self.assertRaisesRegex(DriveError, "DRIVE_STATE_KEY_INVALID"):
            EncryptedStateStore(directory, key)
        key.write_bytes(b"0123456789abcdef" * 4 + b"\n")
        key.chmod(0o644)
        with self.assertRaisesRegex(DriveError, "DRIVE_STATE_PERMISSION_INVALID"):
            EncryptedStateStore(directory, key)

    def test_spool_copies_only_exact_ciphertext_and_never_overwrites(self):
        import os
        from types import SimpleNamespace
        from backup_drive_enqueue import enqueue, SpoolError

        source, inbox = self.tmp_path / "source", self.tmp_path / "inbox"
        source.mkdir(mode=0o700)
        inbox.mkdir(mode=0o700)
        (inbox / ".spool.lock").touch(mode=0o600)
        name = "efhc-recovery-20270102T010203Z-TEST.tar.gz.enc"
        data = b"opaque fixture"
        sha = hashlib.sha256(data).hexdigest()
        original = source / name
        original.write_bytes(data)
        original.chmod(0o600)
        sidecar = source / (name + ".sha256")
        sidecar.write_text(sha + "  " + name + "\n")
        sidecar.chmod(0o600)
        self.enterContext(patch.object(os, "fstatvfs", lambda _: SimpleNamespace(f_bavail=1000000, f_frsize=4096)))
        enqueue(name, source, inbox, os.geteuid(), os.getegid(), source_owner=os.geteuid())
        assert (inbox / name).read_bytes() == original.read_bytes() == data
        assert (inbox / (name + ".sha256")).read_bytes() == sidecar.read_bytes()
        enqueue(name, source, inbox, os.geteuid(), os.getegid(), source_owner=os.geteuid())
        assert len(list(inbox.iterdir())) == 3
        original.write_bytes(b"wrong")
        with self.assertRaisesRegex(SpoolError, "DRIVE_SPOOL_SOURCE_INVALID"):
            enqueue(name, source, inbox, os.geteuid(), os.getegid(), source_owner=os.geteuid())
        assert (inbox / name).read_bytes() == data


    def test_drain_wake_at_final_transition_is_not_lost_and_error_does_not_spin(self):
        import backup_drive_daemon as daemon

        class InlineThread:
            def __init__(self, target, daemon):
                self.target = target
            def start(self):
                self.target()

        self.enterContext(patch.object(daemon, "Thread", InlineThread))
        class Worker:
            owner = "owner"
            def __init__(self, fail):
                self.calls = 0
                self.service = None
                self.fail = fail
            def status(self, owner):
                self.calls += 1
                if self.calls == 2 and self.fail:
                    raise DriveError("DRIVE_RETRY_REQUIRED")
                # Constructor status is call 1; first pass 2; final snapshot 3.
                # Wake exactly after the empty-loop break, before final active transition.
                if self.calls == 3:
                    self.service.wake()
                return {"state": "connected"}
        for fail, expected_calls in ((False, 5), (True, 3)):
            worker = Worker(fail)
            service = daemon.Service(worker, self.tmp_path)
            worker.service = service
            service.wake()
            assert worker.calls == expected_calls
            assert not service.active and not service.wake_requested
            assert service.last_error == ("DRIVE_RETRY_REQUIRED" if fail else None)


    def test_seed_queues_only_latest_verified_generation(self):
        import backup_broker as broker

        class Repository:
            def __init__(self):
                self.items = [{"id": "efhc-recovery-20270102T010203Z-new.tar.gz.enc"},
                              {"id": "efhc-recovery-20270101T010203Z-old.tar.gz.enc"}]
            def history(self):
                return self.items
            def script(self, basename):
                assert basename == "backup_drive_enqueue.py"
                return "/active/backup_drive_enqueue.py"
        repo = Repository()
        calls = []
        self.enterContext(patch.object(broker, "run_output", lambda command, **kwargs: calls.append(command)))
        broker.seed_latest_drive_backup(repo)
        assert calls == [["/usr/bin/python3", "/active/backup_drive_enqueue.py", repo.items[0]["id"]]]
        repo.items = []
        broker.seed_latest_drive_backup(repo)
        assert len(calls) == 1


    def test_pid_lease_only_matches_current_process_and_private_marker(self):
        import os
        from backup_broker import drive_reload_requested

        marker = self.tmp_path / "marker"
        start = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
        marker.write_text(f"{os.getpid()}:{start}\n")
        marker.chmod(0o600)
        self.assertTrue(drive_reload_requested(marker, owner=os.geteuid()))
        marker.write_text(f"{os.getpid() + 1}:{start}\n")
        self.assertFalse(drive_reload_requested(marker, owner=os.geteuid()))
        marker.write_text(f"{os.getpid()}:{start}\n")
        marker.chmod(0o644)
        self.assertFalse(drive_reload_requested(marker, owner=os.geteuid()))

    def test_optional_spool_dropin_keeps_canonical_units_and_timer(self):
        root = Path(__file__).resolve().parents[2] / "scripts/release"
        migration = (root / "backup_drive_migrate_units.sh").read_text()
        dropin = (root / "systemd/efhc-drive-spool.conf").read_bytes()
        backup = (root / "systemd/efhc-backup.service").read_bytes()
        broker = (root / "systemd/efhc-backup-broker.service").read_bytes()
        for raw in (dropin, backup, broker):
            self.assertIn(hashlib.sha256(raw).hexdigest(), migration)
        self.assertIn(b"RestrictAddressFamilies=AF_UNIX", broker)
        self.assertIn(b"ProtectSystem=strict", backup)
        self.assertIn(b"ReadWritePaths=-/var/lib/efhc-drive/inbox -/var/lib/efhc-drive/status", dropin)
        self.assertIn(b"InaccessiblePaths=-/var/lib/efhc-drive/config -/var/lib/efhc-drive/state -/var/lib/efhc-drive/worker.key", dropin)
        self.assertNotIn("systemctl restart efhc-backup", migration)
        self.assertNotIn("systemctl stop efhc-backup", migration)
        self.assertNotIn("efhc-backup.timer", migration)
        self.assertIn("idle_reload", migration)
        self.assertIn("Canonical backup base unit drift", migration)


    def test_host_loader_reads_only_exact_shared_source_without_fastapi(self):
        import subprocess
        root = Path(__file__).resolve().parents[2]
        scripts = root / "scripts/release"
        source = root / "backend/app/services/admin/backup_drive_worker.py"
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c",
             "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
             "import backup_drive_contract as c; "
             "assert c._SOURCE == Path(sys.argv[2]); "
             "assert 'fastapi' not in sys.modules",
             str(scripts), str(source)],
            capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
