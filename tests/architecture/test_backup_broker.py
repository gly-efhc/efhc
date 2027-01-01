"""Synthetic host broker regression; no real database or VPS."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "backup_broker", ROOT / "scripts/release/backup_broker.py"
)
broker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(broker)
BACKUP = "efhc-recovery-20270101T031000Z-abc123.tar.gz.enc"


def private_write(path, content):
    path.write_bytes(content)
    path.chmod(0o600)


def artifact(repo, data=b"ciphertext"):
    checksum = hashlib.sha256(data).hexdigest()
    private_write(repo.backups / BACKUP, data)
    private_write(repo.backups / (BACKUP + ".sha256"), f"{checksum}  {BACKUP}\n".encode())
    return checksum


def make_gpg_fixture(repo):
    key = repo.shared / "backup.key"
    private_write(key, b"synthetic-non-production-key-012345678901234567890\n")
    ghome = repo.state / ".gnupg-test"
    ghome.mkdir(mode=0o700)
    gpg = [
        "/usr/bin/gpg", "--no-options", "--homedir", str(ghome),
        "--batch", "--quiet", "--pinentry-mode", "loopback",
        "--passphrase-file", str(key), "--no-symkey-cache",
    ]
    zipdata = io.BytesIO()
    version = "1.0.1"
    with zipfile.ZipFile(zipdata, "w") as z:
        z.writestr("VERSION", f"{version}\n".encode())
    package = f"EFHC_Bot_v{version.replace('.', '_')}.zip"
    zip_bytes = zipdata.getvalue()
    members = {
        "postgres.dump": b"synthetic custom archive bytes",
        "release.env": b"TEST_SENTINEL_NOT_EXPORTED=fixture\n",
        package: zip_bytes,
        package + ".sha256": f"{hashlib.sha256(zip_bytes).hexdigest()}  {package}\n".encode(),
    }
    members["MANIFEST.sha256"] = "".join(
        f"{hashlib.sha256(data).hexdigest()}  {name}\n"
        for name, data in members.items()
    ).encode()
    tar_bytes = io.BytesIO()
    with tarfile.open(fileobj=tar_bytes, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    ciphertext = subprocess.run(
        gpg + ["--cipher-algo", "AES256", "--compress-algo", "none",
               "--symmetric", "--output", "-"],
        input=tar_bytes.getvalue(), stdout=subprocess.PIPE, check=True,
    ).stdout
    artifact(repo, ciphertext)
    return gpg


class BackupBrokerTest(unittest.TestCase):
    def setUp(self):
        # Keep GnuPG's Unix socket names below the host path length limit.
        temporary = tempfile.TemporaryDirectory(prefix="efhc-broker-")
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve() / "home"
        home.mkdir(mode=0o700)
        for name in ("backups", "shared"):
            (home / name).mkdir(mode=0o700)
        self.repo = broker.Repository(home, owner=os.getuid())

    def patch(self, target, attribute, value):
        return self.enterContext(mock.patch.object(target, attribute, value))

    def test_backend_image_only_attests_exact_managed_peer(self):
        container = "a" * 64
        source = "b" * 40
        image = "sha256:" + "c" * 64
        row = [container, "efhc-fixture", "backend", True, "running",
               image, "efhc-backend:" + source]
        with mock.patch.object(
            broker, "run_output", return_value=json.dumps(row).encode(),
        ) as call:
            self.assertEqual(
                broker.host_backend_image("efhc-fixture", container),
                {"source_sha": source, "image_digest": image},
            )
            argv = call.call_args.args[0]
            self.assertEqual(argv[-1], container)
            self.assertNotIn("Config.Env", " ".join(argv))
            self.assertEqual(call.call_args.kwargs,
                             {"limit": 1024, "timeout": 2})
            for i, invalid in ((0, "d" * 64), (1, "other"),
                               (2, "scheduler"), (3, False),
                               (4, "exited"), (5, "latest"),
                               (6, "efhc-backend:latest")):
                wrong = row.copy()
                wrong[i] = invalid
                call.return_value = json.dumps(wrong).encode()
                self.assertEqual(
                    broker.host_backend_image("efhc-fixture", container),
                    {},
                )
            call.reset_mock()
            self.assertEqual(broker.host_backend_image("other/../", container), {})
            self.assertEqual(broker.host_backend_image("efhc-fixture", "bad"), {})
            call.assert_not_called()

    def test_history_and_download_verify_private_file_and_checksum(self):
        repo = self.repo
        checksum = artifact(repo)
        assert repo.history() == [{
            "id": BACKUP, "created_at": "2027-01-01T03:10:00+00:00",
            "size_bytes": 10, "sha256": checksum,
        }]
        stream, name, size, digest = repo.open_full(BACKUP)
        with stream:
            assert (name, size, digest, stream.read()) == (
                BACKUP, 10, checksum, b"ciphertext",
            )
        private_write(repo.backups / BACKUP, b"tampered!!")
        with self.assertRaisesRegex(broker.Rejected, "BACKUP_INTEGRITY_FAILED"):
            repo.open_full(BACKUP)
        with self.assertRaises(broker.Rejected):
            repo.open_full("../release.env")
        (repo.backups / BACKUP).unlink()
        (repo.backups / BACKUP).symlink_to(repo.home / "shared")
        assert repo.history() == []

    def test_jobs_persist_idempotency_and_prevent_concurrent_creation(self):
        repo = self.repo
        artifact(repo)
        gate = threading.Event()
        done = threading.Event()
        calls = []
        jobs = broker.Jobs(repo)

        def create():
            calls.append("create")
            assert gate.wait(3)
            return BACKUP

        self.patch(repo, "create", create)
        original = jobs.change

        def change(task, state, *args, **kwargs):
            original(task, state, *args, **kwargs)
            if state == "ready":
                done.set()

        self.patch(jobs, "change", change)
        identifier = str(uuid.uuid4())
        payload = {"request_id": identifier, "kind": "full", "backup_id": None}
        assert jobs.submit(payload)["state"] == "queued"
        assert jobs.active()["id"] == identifier
        assert jobs.submit(payload)["id"] == identifier
        with self.assertRaisesRegex(broker.Rejected, "IDEMPOTENCY_CONFLICT"):
            jobs.submit(dict(payload, kind="database"))
        with self.assertRaisesRegex(broker.Rejected, "BACKUP_BUSY"):
            jobs.submit(dict(payload, request_id=str(uuid.uuid4())))
        gate.set()
        assert done.wait(3)
        assert calls == ["create"]
        assert jobs.get(identifier)["filename"] == BACKUP
        assert jobs.active() is None
        reloaded = broker.Jobs(repo)
        assert reloaded.submit(payload)["state"] == "ready"
        assert calls == ["create"]

    def test_restart_interrupts_without_replay_and_cleans_plaintext(self):
        repo = self.repo
        identifier = str(uuid.uuid4())
        broker.atomic_json(repo.state / (identifier + ".json"), {
            "id": identifier, "state": "running", "kind": "database",
            "requested_backup_id": None, "backup_id": None,
            "size_bytes": None, "sha256": None, "error_code": None,
            "updated_at": time.time(),
        })
        scratch = repo.state / ".export.dead"
        scratch.mkdir(mode=0o700)
        private_write(scratch / "postgres.dump", b"fixture only")
        jobs = broker.Jobs(repo)
        assert jobs.get(identifier)["error_code"] == "INTERRUPTED"
        assert not scratch.exists()
        assert jobs.active() is None

    def test_peer_credentials_and_container_cgroup_are_checked(self):
        class Peer:
            @staticmethod
            def getsockopt(*_):
                return struct.pack("3i", 321, 1234, 1235)

        identity = "a" * 64
        self.patch(Path, "read_text",
                   lambda _: f"0::/system.slice/docker-{identity}.scope\n")
        assert broker.peer_is_backend(Peer(), 1234, 1235, identity)
        assert not broker.peer_is_backend(Peer(), 9999, 1235, identity)
        assert not broker.peer_is_backend(Peer(), 1234, 1235, "b" * 64)

    @unittest.skipUnless(Path("/usr/bin/gpg").is_file(), "GPG unavailable")
    def test_actual_gpg_database_export_contains_no_environment_or_package(self):
        repo = self.repo
        gpg = make_gpg_fixture(repo)
        info = repo.home / "fixture-info.sh"
        private_write(info, b"#!/bin/sh\ncat >/dev/null\nprintf ';     Dumped from database version: 19.0\\n'\n")
        self.patch(repo, "script", lambda name: info if name == "backup_dump_info.sh" else None)
        identifier = str(uuid.uuid4())
        # Export must publish owner-only ciphertext even outside service umask.
        previous_umask = os.umask(0o022)
        try:
            size, digest = repo.export_database(BACKUP, identifier)
        finally:
            os.umask(previous_umask)
        published = (repo.state / (identifier + ".enc")).stat()
        self.assertEqual(stat.S_IMODE(published.st_mode), 0o600)
        self.assertEqual(published.st_uid, repo.owner)
        self.assertEqual(published.st_nlink, 1)
        with repo.open_export(identifier, size, digest) as stream:
            encrypted = stream.read()
        plain = subprocess.run(
            gpg + ["--decrypt"], input=encrypted, stdout=subprocess.PIPE, check=True
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
            assert set(tar.getnames()) == {"postgres.dump", "metadata.json", "MANIFEST.sha256"}
            dump = tar.extractfile("postgres.dump").read()
            metadata_bytes = tar.extractfile("metadata.json").read()
            assert dump == b"synthetic custom archive bytes"
            assert json.loads(metadata_bytes) == {
                "format": "EFHC_DB_BACKUP", "version": "1.0.1",
                "database_major": 19, "created_at": "2027-01-01T03:10:00+00:00",
                "source_backup_id": BACKUP,
            }
            assert tar.extractfile("MANIFEST.sha256").read().decode() == (
                f"{hashlib.sha256(dump).hexdigest()}  postgres.dump\n"
                f"{hashlib.sha256(metadata_bytes).hexdigest()}  metadata.json\n"
            )
        assert not list(repo.state.glob(".export.*"))

    def test_unix_http_protocol_head_and_stream(self):
        repo = self.repo
        import http.client

        checksum = artifact(repo)
        jobs = broker.Jobs(repo)
        address = repo.state / "fixture.sock"
        self.patch(broker, "peer_is_backend", lambda *_: True)
        server = broker.Broker(address, jobs, 1000, 1000, "a" * 64)
        server.server_bind()
        server.server_activate()
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()

        class Connection(http.client.HTTPConnection):
            def connect(self):
                self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                self.sock.settimeout(3)
                self.sock.connect(str(address))

        def request(method, path, body=None, headers=None):
            connection = Connection("localhost", timeout=3)
            try:
                if body is None:
                    connection.request(method, path, headers=headers or {})
                    response = connection.getresponse()
                else:
                    # The broker deliberately rejects unknown POST routes before
                    # reading their bodies. Deliver the tiny fixture request in
                    # one write so the client cannot race that immediate close.
                    connection.connect()
                    request_headers = [
                        f"{method} {path} HTTP/1.1",
                        "Host: localhost",
                        f"Content-Length: {len(body)}",
                        "Connection: close",
                    ]
                    request_headers.extend(f"{k}: {v}" for k, v in (headers or {}).items())
                    wire = ("\r\n".join(request_headers) + "\r\n\r\n").encode("ascii") + body
                    connection.sock.sendall(wire)
                    response = http.client.HTTPResponse(connection.sock, method=method)
                    response.begin()
                return response.status, dict(response.headers), response.read()
            finally:
                connection.close()

        try:
            assert json.loads(request("GET", "/backup/status")[2]) == {
                "available": True, "active_job": None,
            }
            uri = f"/backup/backups/{BACKUP}/full"
            status, headers, body = request("HEAD", uri)
            assert status == 200 and body == b""
            assert headers["Content-Length"] == "10"
            assert headers["X-Checksum-SHA256"] == checksum
            assert headers["Content-Disposition"] == f'attachment; filename="{BACKUP}"'
            assert request("GET", uri)[2] == b"ciphertext"
            assert request("GET", "/backup/backups/../release.env/full")[0] == 404
            assert request("POST", "/backup/jobs", b'{"kind":"full","kind":"database"}',
                           {"Content-Type": "application/json"})[0] == 400
            assert request("POST", "/backup/restore", b"{}", {"Content-Type": "application/json"})[0] == 404
        finally:
            server.shutdown()
            worker.join(timeout=3)
            server.server_close()
            address.unlink(missing_ok=True)

    def test_stale_backend_denied_then_restart_after_job(self):
        instance = object.__new__(broker.Broker)
        instance.backend_pid = 123
        instance.uid = 1000
        instance.gid = 1000
        instance.container_id = "a" * 64

        class Active:
            running = True
            def clean(self):
                pass
            def active(self):
                return {"state": "running"} if self.running else None

        instance.jobs = Active()
        self.patch(broker, "backend_process_matches", lambda *_: False)
        self.patch(broker, "peer_is_backend", lambda *_: True)
        assert not instance.verify_request(object(), None)
        instance.service_actions()  # Existing backup continues.
        instance.jobs.running = False
        with self.assertRaisesRegex(OSError, "managed backend identity changed"):
            instance.service_actions()
