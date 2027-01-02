"""Offline exact 0006 controller/worker compatibility tests."""
import hashlib
import json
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
        with patch.object(install,"MIGRATION_APPROVAL",None),patch.object(
                install.prior,"transport_for") as transport:
            with self.assertRaises(ValueError):
                install.migrate(Mock(),"{}","not-approved")
            transport.assert_not_called()
        with patch.object(install.prior,"transport_for") as transport,patch("builtins.print"):
            install.start(Mock(),"{}","not-approved")
            transport.assert_not_called()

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
