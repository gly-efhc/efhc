import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts/release"))
from database_import_bundle import extract, ImportState


class ImportBundleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)

    def bundle(self, metadata=None, extra=None, invalid_hash=False):
        meta = {
            "format": "EFHC_DB_BACKUP_V1", "version": "1.0.2",
            "database_major": 19,
            "created_at": "2026-12-31T23:00:00+00:00",
            "source_backup_id": "efhc-recovery-20261231T230000Z-abc.tar.gz.enc",
        }
        meta.update(metadata or {})
        payload = {
            "postgres.dump": b"PGDMPsynthetic",
            "metadata.json": json.dumps(meta).encode(),
        }
        manifest = "".join(
            f"{hashlib.sha256(data).hexdigest()}  {name}\n"
            for name, data in payload.items()
        )
        payload["MANIFEST.sha256"] = manifest.encode()
        if invalid_hash:
            payload["postgres.dump"] += b"modified"
        archive = self.root / "database.tar"
        with tarfile.open(archive, "w:gz") as out:
            for name, data in payload.items():
                member = tarfile.TarInfo(name)
                member.size = len(data)
                out.addfile(member, io.BytesIO(data))
            if extra:
                out.addfile(extra, io.BytesIO(b"") if extra.isfile() else None)
        return archive

    def test_accept_exact_database_members(self):
        destination = self.root / "payload"
        extract(self.bundle(), destination, "1.0.2", 19, 10000)
        self.assertEqual(
            (destination / "postgres.dump").read_bytes(),
            b"PGDMPsynthetic",
        )

    def test_reject_wrong_version_or_major(self):
        for wrong in ({"version": "1.0.1"}, {"database_major": 18}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                extract(self.bundle(wrong), self.root / "payload",
                        "1.0.2", 19, 10000)
            self.assertFalse((self.root / "payload").exists())

    def test_reject_modified_payload(self):
        with self.assertRaises(ValueError):
            extract(self.bundle(invalid_hash=True), self.root / "payload",
                    "1.0.2", 19, 10000)

    def test_reject_extra_members_and_links(self):
        for name in ("postgres.dump", "../release.env", "release.env"):
            member = tarfile.TarInfo(name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                extract(self.bundle(extra=member), self.root / "payload",
                        "1.0.2", 19, 10000)
        member = tarfile.TarInfo("link")
        member.type = tarfile.SYMTYPE
        member.linkname = "/etc/passwd"
        with self.assertRaises(ValueError):
            extract(self.bundle(extra=member), self.root / "payload",
                    "1.0.2", 19, 10000)

    def test_reject_expanded_size_limit(self):
        with self.assertRaises(ValueError):
            extract(self.bundle(), self.root / "payload",
                    "1.0.2", 19, 5)

    def test_state_is_single_use_and_requires_fence(self):
        home = self.root / "home"
        home.mkdir(mode=0o700)
        (home / "shared").mkdir(mode=0o700)
        state = ImportState(home)
        with self.assertRaises(ValueError):
            state.begin("1.0.2", "a" * 40, "b" * 64, False)
        state.begin("1.0.2", "a" * 40, "b" * 64, True)
        state.advance("pending", "validated")
        state.advance("validated", "committed")
        with self.assertRaises(ValueError):
            state.begin("1.0.2", "a" * 40, "b" * 64, True)
        with self.assertRaises(ValueError):
            state.advance("pending", "validated")

    def test_state_rejects_existing_managed_config(self):
        home = self.root / "home"
        home.mkdir(mode=0o700)
        (home / "shared").mkdir(mode=0o700)
        (home / "shared/release.env").write_text("existing")
        with self.assertRaises(ValueError):
            ImportState(home).begin("1.0.2", "a" * 40, "b" * 64, True)

    def test_reject_extended_tar_header(self):
        member = tarfile.TarInfo("extended")
        member.type = tarfile.XHDTYPE
        with self.assertRaises(ValueError):
            extract(self.bundle(extra=member), self.root / "payload",
                    "1.0.2", 19, 10000)

    def test_state_rejects_nonempty_prior_release_directory(self):
        home = self.root / "home"
        home.mkdir(mode=0o700)
        (home / "shared").mkdir(mode=0o700)
        (home / "releases").mkdir(mode=0o700)
        (home / "releases/old").mkdir()
        with self.assertRaises(ValueError):
            ImportState(home).begin("1.0.2", "a" * 40, "b" * 64, True)
