"""Exact candidate read-only preflight; no SSH, files or RELEASE execution."""
import json
import time
import unittest

from bridge import release_series_next as series
from bridge import release_series_preflight as preflight
from bridge import release_apply_recovery as recovery
from bridge import release_update_next as legacy


class SeriesPreflightTest(unittest.TestCase):
    def fixture(self):
        c=dict(series.APPROVED_TARGET,expires_at=int(time.time())+300)
        receipt={k:v for k,v in c.items()
                 if k not in {"source_tree","verifier_blob_sha","expires_at"}}
        receipt.update(status="SIGNED_CANDIDATE_VERIFIED",extract="PASS",inner_verify="PASS",
            inspect="PASS",runtime="NOT_RUN",publication="NOT_PUBLISHED",
            signature_sha256=series.APPROVED_SIGNATURE,keyring_sha256=series.APPROVED_KEYRING)
        self.assertEqual(series.configured_candidate(json.dumps({"expected":c,"verified":receipt})),(c,receipt))
        return c,receipt

    def test_only_readonly_fixed_payload(self):
        c,receipt=self.fixture()
        for script in (preflight.WORKER_ONLY,preflight.READ_ONLY):
            compile(recovery.constants()+preflight.prefix(c,receipt)+legacy.COMMON+script,
                    "<series-readonly>","exec")
            self.assertNotIn('"command":"submit"',script)
            self.assertNotIn('os.replace(',script)
            self.assertIn('journal_idle',script)
        self.assertNotIn('verify_fresh_backup(stable,0)',preflight.WORKER_ONLY)
        self.assertIn('"check","--from"',preflight.READ_ONLY)

    def test_exact_target_pins_cannot_be_replaced(self):
        c,receipt=self.fixture()
        for key in ("source_sha","manifest_sha256","inner_zip_sha256","sfx_sha256","series"):
            wrong=dict(c)
            wrong[key]="0005" if key=="series" else "f"*len(c[key])
            with self.assertRaises(ValueError):
                series.configured_candidate(json.dumps({"expected":wrong,"verified":receipt}))
        with self.assertRaises(ValueError):
            series.configured_candidate(json.dumps({"expected":c,"verified":dict(receipt,
                signature_sha256="f"*64)}))
