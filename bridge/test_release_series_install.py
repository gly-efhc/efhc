"""Offline exact 0006 controller/worker compatibility tests."""
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

from bridge import release_apply_recovery as recovery
from bridge import release_series_install as install
from bridge import release_series_next as series
from bridge import release_update_next as legacy


class SeriesInstallTest(unittest.TestCase):
    def fixture(self):
        c=dict(series.APPROVED_TARGET,expires_at=int(time.time())+300)
        receipt={k:v for k,v in c.items()
            if k not in {"source_tree","verifier_blob_sha","expires_at"}}
        receipt.update(status="SIGNED_CANDIDATE_VERIFIED",extract="PASS",inner_verify="PASS",
            inspect="PASS",runtime="NOT_RUN",publication="NOT_PUBLISHED",
            signature_sha256=series.APPROVED_SIGNATURE,keyring_sha256=series.APPROVED_KEYRING)
        return c,receipt

    def test_exact_worker_and_fixed_scripts_compile(self):
        c,receipt=self.fixture()
        self.assertEqual(hashlib.sha256(recovery.worker_source().encode()).hexdigest(),
                         install.NEW_WORKER_SHA)
        prefix=recovery.constants()+install.pins(c,receipt,True)+legacy.COMMON+install.FULL_CHECK
        for script in (install.START,install.STATUS,install.POST):
            compile(prefix+script,"<isolated-series-update>","exec")
        compile(recovery.constants()+install.pins(c,receipt,False)+legacy.COMMON+
                install.WORKER_CHECK+install.MIGRATE,"<isolated-worker-migrate>","exec")
        self.assertIn('stage_numbered()',install.START)
        self.assertIn('"command":"submit"',install.START)
        self.assertNotIn('"command":"submit"',install.STATUS)
        self.assertNotIn('"command":"submit"',install.POST)
        self.assertIn("LOCK_EX|fcntl.LOCK_NB",install.MIGRATE)
        self.assertIn("os.replace(next_worker,worker)",install.MIGRATE)

    def test_separate_approval_required_no_transport(self):
        self.assertEqual(install.MIGRATION_APPROVAL,"Sentinel_efe2ed8c155c8191b3cb470075932add")
        with patch.object(install,"MIGRATION_APPROVAL",None),patch.object(
                install.prior,"transport_for") as transport:
            with self.assertRaises(ValueError):
                install.migrate(Mock(),"{}","not-approved")
            transport.assert_not_called()
        with patch.object(install.prior,"transport_for") as transport,patch("builtins.print"):
            install.start(Mock(),"{}","not-approved")
            transport.assert_not_called()


    def test_protected_migration_fixture_preserves_journal_and_config(self):
        # Synthetic local files only, no host transport or real worker.
        for case in ("success","busy","locked","wrong-worker","journal-race"):
            with self.subTest(case=case),tempfile.TemporaryDirectory() as scratch:
                root=Path(scratch);state=root/"state";state.mkdir()
                worker=root/"worker.py";config=root/"worker.json"
                old=b"print('old fixture')\n";new=b"print('new fixture')\n"
                digest=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
                old_sha=hashlib.sha256(old).hexdigest()
                new_sha=hashlib.sha256(new).hexdigest()
                journal=state/"state.json";config_bytes=b"synthetic configuration"
                journal_bytes=json.dumps({"active":"busy" if case=="busy" else None}).encode()
                for path,content in ((worker,b"changed" if case=="wrong-worker" else old),
                    (config,config_bytes),(journal,journal_bytes),(state/"state.lock",b""),
                    (state/"execution.lock",b"")):
                    path.write_bytes(content);path.chmod(0o600)
                initial=worker.read_bytes()
                def safe(path):
                    if path.is_symlink() or not path.is_file() or path.stat().st_mode&0o077:
                        raise ValueError("fixture path")
                def put(path,data):
                    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"wb") as stream:
                        stream.write(data)
                def prior_proof():
                    if case=="journal-race":journal.write_bytes(b'{"active":null,"changed":true}')
                    return {"status":"PASS","worker_sha256":old_sha,
                            "journal_idle":True,"prior_receipt":True}
                payload=json.dumps({"worker":new.decode(),"sha256":new_sha}).encode()
                namespace={"json":json,"sys":SimpleNamespace(stdin=SimpleNamespace(buffer=io.BytesIO(payload))),
                    "hashlib":hashlib,"os":os,"stat":stat,"fcntl":fcntl,"root":root,
                    "state":state,"worker":worker,"config":config,"NEW_WORKER_SHA":new_sha,
                    "EXPECTED_OLD_WORKER":old_sha,"verify_prior":prior_proof,"safe":safe,
                    "digest":digest,"put":put,"sync_dir":lambda _:None}
                with (state/"execution.lock").open("rb") as external:
                    if case=="locked":fcntl.flock(external,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    if case=="success":
                        output=io.StringIO()
                        with contextlib.redirect_stdout(output):
                            exec(compile(install.MIGRATE,"<fixture-migration>","exec"),namespace)
                        self.assertEqual(worker.read_bytes(),new)
                        self.assertTrue(json.loads(output.getvalue())["journal_unchanged"])
                    else:
                        with self.assertRaises((ValueError,BlockingIOError)):
                            exec(compile(install.MIGRATE,"<fixture-migration>","exec"),namespace)
                        self.assertEqual(worker.read_bytes(),initial)
                self.assertEqual(config.read_bytes(),config_bytes)
                if case!="journal-race":self.assertEqual(journal.read_bytes(),journal_bytes)
                self.assertFalse((root/".series-worker-next").exists())

    def test_prior_and_numbered_status_distinct(self):
        c,_=self.fixture()
        response={"operation_id":series.operation_id(c["source_sha"],c["sfx_sha256"]),
            "target_id":"fixture","action":"update","release_sha":c["source_sha"],
            "artifact_sha256":c["sfx_sha256"],"status":"SUCCEEDED",
            "observed_release_sha":c["source_sha"],"observed_version":"1.0.2",
            "observed_release_id":"1.0.2.0006","health_ok":True}
        self.assertEqual(series.read_result(json.dumps(response),c,"fixture"),response)
        for bad in (dict(response,observed_release_id="1.0.2.0005"),
                    {k:v for k,v in response.items() if k!="observed_release_id"}):
            with self.assertRaises(ValueError):
                series.read_result(json.dumps(bad),c,"fixture")
