"""Synthetic first update gates; no real VPS, file or payment."""
import hashlib,json,unittest
from bridge import release_update_next as u
from bridge import test_signed_verify as fixture

class ReleaseUpdateContractTest(unittest.TestCase):
    def fixture(self):
        c=fixture.SignedVerifyTest().cfg()
        c.update(version="1.0.1",series="0002",fingerprint=u.prior.FINGERPRINT)
        receipt={k:c[k] for k in ("claim","signed_sha256","signed_size","sfx_sha256","sfx_bytes",
            "manifest_sha256","inner_zip_sha256","inner_zip_bytes","fingerprint","source_sha","version","series")}
        receipt.update(status="SIGNED_CANDIDATE_VERIFIED",extract="PASS",inner_verify="PASS",
                       inspect="PASS",runtime="NOT_RUN",publication="NOT_PUBLISHED",
                       signature_sha256="d"*64,keyring_sha256=u.prior.KEYRING_SHA)
        return c,receipt
    def test_requires_durable_exact_series_and_trust(self):
        c,r=self.fixture()
        self.assertEqual(u.config(json.dumps({"expected":c,"verified":r})),(c,r))
        with self.assertRaises(ValueError):
            u.config(json.dumps({"expected":c,"verified":dict(r,keyring_sha256="a"*64)}))
        with self.assertRaises(ValueError):
            u.config(json.dumps({"expected":dict(c,series="0001"),"verified":r}))
        self.assertNotIn('"submit"',u.PREPARE)
        self.assertLess(u.START.index("stage()"),u.START.index('"submit"'))
        self.assertIn('"check","--from"',u.COMMON)
        for script in (u.COMMON,u.PREPARE,u.START,u.STATUS,u.POST):
            compile(script,"<fixed remote>","exec")
    def test_native_update_readback_exact(self):
        c,_=self.fixture()
        op=hashlib.sha256(("EFHC-UPDATE:"+c["source_sha"]+":"+c["sfx_sha256"]).encode()).hexdigest()[:32]
        ok={"operation_id":op,"target_id":u.prior.META["target_id"],"status":"SUCCEEDED","action":"update",
            "release_sha":c["source_sha"],"artifact_sha256":c["sfx_sha256"],"observed_release_sha":c["source_sha"],
            "observed_version":c["version"],"health_ok":True}
        self.assertEqual(u.read_result(json.dumps(ok),c),ok)
        for bad in (dict(ok,observed_version="1.0.0"),dict(ok,health_ok=False),dict(ok,artifact_sha256="f"*64)):
            with self.assertRaises(ValueError):u.read_result(json.dumps(bad),c)
if __name__=="__main__":unittest.main()
