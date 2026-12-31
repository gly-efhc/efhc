"""Disposable GnuPG enrollment and fixed transport tests; no real keys."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import Mock, patch

from bridge.backup_delivery import DeliveryUnavailable, FixtureConfig
from bridge.signing_enrollment import make_enrollment_handler, passphrase_fields, reply
from bridge.signing_enrollment_worker import EnrollmentError, operate
from bridge.test_control_plane import Socket

OWNER = b"synthetic-owner-authorization-0000"
PHRASE = b"synthetic-only@strong-phrase-42"
ORIGIN = "https://fixture.invalid"
AUTH = b"Authorization: Basic " + base64.b64encode(b"owner:" + OWNER)


def http(handler, method, path, headers=(), body=b""):
    request = method + b" " + path + b" HTTP/1.0\r\n"
    request += b"".join(header + b"\r\n" for header in headers)
    request += b"\r\n" + body
    connection = Socket(request)
    logs = io.StringIO()
    with contextlib.redirect_stderr(logs):
        handler(connection, ("127.0.0.1", 12345), Mock())
    assert logs.getvalue() == ""
    header, response = bytes(connection.output).split(b"\r\n\r\n", 1)
    assert OWNER not in header + response and PHRASE not in header + response
    return int(header.split()[1]), header, response


def form(body):
    return [
        AUTH, b"Origin: " + ORIGIN.encode("ascii"),
        b"Content-Type: application/x-www-form-urlencoded",
        b"Content-Length: " + str(len(body)).encode("ascii"),
    ]


class EnrollmentTest(unittest.TestCase):
    def test_disposable_gpg_archive_restore_and_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(operate(root, "status"), ({"status": "NOT_STARTED"}, b""))
            meta, encrypted = operate(root, "create", PHRASE)
            self.assertEqual(meta["status"], "READY")
            self.assertRegex(meta["fingerprint"], r"^[A-F0-9]{40}$")
            self.assertEqual(meta["sha256"], hashlib.sha256(encrypted).hexdigest())
            self.assertEqual(meta["size"], len(encrypted))
            self.assertNotIn(b"PRIVATE KEY BLOCK", encrypted)
            self.assertEqual(operate(root, "create", PHRASE), (meta, b""))
            self.assertEqual(operate(root, "status"), (meta, b""))
            self.assertEqual(operate(root, "download"), (meta, encrypted))
            self.assertEqual({p.name for p in root.iterdir()},
                             {"state.json", "backup.tar.gz.gpg", "lock"})
            self.assertEqual((root / "backup.tar.gz.gpg").stat().st_mode & 0o777, 0o600)

    def test_failed_generation_requires_review_no_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch("bridge.signing_enrollment_worker.encrypted_archive",
                       side_effect=EnrollmentError("synthetic failure")) as generate:
                with self.assertRaises(EnrollmentError):
                    operate(root, "create", PHRASE)
                self.assertEqual(operate(root, "create", PHRASE),
                                 ({"status": "RECONCILE_REQUIRED"}, b""))
                generate.assert_called_once()

    def test_owner_auth_and_passphrase_input_are_separate(self):
        config = FixtureConfig(OWNER, ORIGIN, int(time.time()) + 300)
        data = b"synthetic-ciphertext"
        meta = {"status": "READY", "fingerprint": "A" * 40,
                "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        transport = Mock()
        transport.call.return_value = (meta, data)
        handler = make_enrollment_handler(config, transport)
        body = urlencode({"passphrase": PHRASE.decode(), "repeat": PHRASE.decode()}).encode()
        self.assertEqual(passphrase_fields(body), PHRASE)
        self.assertEqual(http(handler, b"GET", b"/enroll")[0], 401)
        self.assertEqual(http(handler, b"GET", b"/enroll", [AUTH])[0], 200)
        self.assertEqual(http(handler, b"POST", b"/enroll/create", [AUTH], body)[0], 403)
        bad = urlencode({"passphrase": PHRASE.decode(), "repeat": "wrong"}).encode()
        self.assertEqual(http(handler, b"POST", b"/enroll/create", form(bad), bad)[0], 400)
        transport.call.assert_not_called()
        code, header, response = http(handler, b"POST", b"/enroll/create", form(body), body)
        self.assertEqual((code, response), (200, data))
        self.assertIn(b'filename="EFHC_RELEASE_SIGNING_BACKUP.tar.gz.gpg"', header)
        self.assertIn(b"Cache-Control: no-store", header)
        transport.call.assert_called_once_with("create", config.expires_at, PHRASE)

    def test_transport_reply_validates_ciphertext(self):
        data = b"synthetic-ciphertext"
        import json
        meta = {"status": "READY", "fingerprint": "A" * 40,
                "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        line = json.dumps(meta).encode() + b"\n"
        self.assertEqual(reply(line + data, "create"), (meta, data))
        with self.assertRaises(DeliveryUnavailable):
            reply(line + b"other", "create")
        with self.assertRaises(DeliveryUnavailable):
            reply(line + data, "status")



    def test_read_only_inspection_never_creates_or_returns_backup(self):
        import json
        from bridge.signing_enrollment_worker import inspect_state
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "absent"
            self.assertEqual(inspect_state(root), ({"status": "NOT_STARTED"}, b""))
            self.assertFalse(root.exists())
            root.mkdir(mode=0o700)
            state = root / "state.json"
            state.write_text('{"status":"STARTED"}')
            state.chmod(0o600)
            before = state.read_bytes()
            self.assertEqual(inspect_state(root), ({"status": "RECONCILE_REQUIRED"}, b""))
            self.assertEqual(state.read_bytes(), before)
            self.assertEqual({p.name for p in root.iterdir()}, {"state.json"})
            data = b"synthetic-ciphertext"
            backup = root / "backup.tar.gz.gpg"
            backup.write_bytes(data)
            backup.chmod(0o600)
            meta = {"status": "READY", "fingerprint": "A" * 40,
                    "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            state.write_text(json.dumps(meta))
            self.assertEqual(inspect_state(root), (meta, b""))
            self.assertEqual(backup.read_bytes(), data)
            line = json.dumps(meta).encode() + b"\n"
            with self.assertRaises(DeliveryUnavailable):
                reply(line + data, "inspect")



    def test_disposable_rsa4096_cms_gpg_recovery(self):
        import io
        import shutil
        import tarfile
        from bridge.signing_enrollment_worker import (
            command_bytes, fingerprint, gpg, json_bytes, kill_agent,
        )
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            recipient = work / "recipient"
            command_bytes(["/usr/bin/ssh-keygen", "-q", "-t", "rsa", "-b", "4096",
                           "-N", "", "-f", str(recipient)])
            public = " ".join((work / "recipient.pub").read_text().split()[:2])
            expected = command_bytes(["/usr/bin/ssh-keygen", "-lf", "-", "-E", "sha256"],
                                     (public + "\n").encode()).decode().split()[1]
            payload = json_bytes({"public": public, "fingerprint": expected})
            root = work / "managed"
            meta, body = operate(root, "create-cms", payload)
            self.assertEqual(body, b"")
            self.assertEqual(meta["format"], "CMS")
            self.assertEqual(meta["status"], "READY")
            self.assertEqual(operate(root, "create-cms", payload), (meta, b""))
            _, encrypted = operate(root, "download")
            self.assertEqual(hashlib.sha256(encrypted).hexdigest(), meta["sha256"])
            self.assertEqual({path.name for path in root.iterdir()},
                             {"lock", "state.json", "backup.tar.gz.cms"})
            private_copy = work / "recipient-copy.pem"
            shutil.copyfile(recipient, private_copy)
            private_copy.chmod(0o600)
            command_bytes(["/usr/bin/ssh-keygen", "-p", "-m", "PEM",
                           "-P", "", "-N", "", "-f", str(private_copy)])
            decoded = command_bytes([
                "/usr/bin/openssl", "cms", "-decrypt", "-binary", "-inform", "DER",
                "-inkey", str(private_copy),
            ], encrypted)
            with tarfile.open(fileobj=io.BytesIO(decoded), mode="r:gz") as bundle:
                self.assertEqual(set(bundle.getnames()), {
                    "private-key.asc", "public-key.asc", "fingerprint.txt",
                    "revocation-certificate.rev", "inner-passphrase.txt", "README.txt",
                })
                private = bundle.extractfile("private-key.asc").read()
                public_gpg = bundle.extractfile("public-key.asc").read()
                phrase = bundle.extractfile("inner-passphrase.txt").read().strip()
                identity = bundle.extractfile("fingerprint.txt").read().decode().strip()
            self.assertEqual(identity, meta["fingerprint"])
            recovered, verifier = work / "recovered", work / "verified"
            recovered.mkdir(mode=0o700)
            verifier.mkdir(mode=0o700)
            try:
                gpg(recovered, ["--import"], data=private)
                gpg(verifier, ["--import"], data=public_gpg)
                self.assertEqual(fingerprint(recovered, secret=True), identity)
                self.assertEqual(fingerprint(verifier), identity)
                dummy = work / "dummy"
                signature = work / "dummy.sig"
                dummy.write_bytes(b"EFHC disposable CMS restore proof")
                gpg(recovered, ["--local-user", identity, "--detach-sign",
                               "--output", str(signature), str(dummy)], phrase)
                status = gpg(verifier, ["--status-fd", "1", "--verify",
                                        str(signature), str(dummy)])
                self.assertIn(b"[GNUPG:] VALIDSIG " + identity.encode() + b" ", status)
            finally:
                kill_agent(recovered)
                kill_agent(verifier)


if __name__ == "__main__":
    unittest.main()
