"""Version/series binding: no private key or live artifact is used in tests."""
import json
import tempfile
import unittest
from pathlib import Path
from bridge import artifact_signer as signer
from bridge import signed_verify_worker as worker
from bridge import test_artifact_signer as signer_test
from bridge import test_signed_verify as verify_test
from bridge.signed_verify import verified_result


class ReleaseSeriesTest(unittest.TestCase):
    def test_exact_1_0_1_bundle_and_mismatched_series(self):
        with tempfile.TemporaryDirectory() as path:
            bundle=Path(path)
            c=signer_test.ArtifactSignerTest().fixture(bundle)
            c.update(version="1.0.1",series="0002")
            c=signer.config(json.dumps(c))
            version,series,sfx,zip_name,names=signer.release_names(c)
            self.assertEqual((version,series,sfx,zip_name),("1.0.1","0002","SFX_EFHC_0002.run","EFHC_Bot_v1_0_1.zip"))
            (bundle/signer.SFX).rename(bundle/sfx)
            for previous,current in ((signer.SFX,sfx),(signer.ZIP,zip_name)):
                (bundle/(previous+".sha256")).unlink()
                digest=c["sfx_sha256"] if current==sfx else c["inner_zip_sha256"]
                (bundle/(current+".sha256")).write_text(digest+"  "+current+"\n",encoding="ascii")
            manifest=json.loads((bundle/"SFX_MANIFEST.json").read_bytes())
            manifest.update(version=version,zip_name=zip_name)
            signer_test.json_file(bundle/"SFX_MANIFEST.json",manifest)
            c["manifest_sha256"]=signer.sha(bundle/"SFX_MANIFEST.json")
            evidence=json.loads((bundle/"PACKAGING_EVIDENCE.json").read_bytes())
            evidence.update(version=version,series=series,inner_zip=zip_name,inventory={zip_name:c["inner_zip_sha256"]})
            signer_test.json_file(bundle/"PACKAGING_EVIDENCE.json",evidence)
            provenance=json.loads((bundle/"SOURCE_PROVENANCE.json").read_bytes())
            provenance["build_evidence"]=evidence
            signer_test.json_file(bundle/"SOURCE_PROVENANCE.json",provenance)
            self.assertEqual(set(x.name for x in bundle.iterdir()),names)
            signer.check_bundle(bundle,c)
            with self.assertRaises((ValueError,OSError)):
                signer.check_bundle(bundle,dict(c,series="0001"))

    def test_verifier_series_and_legacy_names(self):
        original=verify_test.SignedVerifyTest().cfg()
        self.assertEqual(worker.release_names(original)[2],worker.SFX)
        candidate=worker.config(json.dumps(dict(original,version="1.0.1",series="0002")))
        v,series,sfx,zip_name,members=worker.release_names(candidate)
        self.assertEqual((v,series,sfx,zip_name),("1.0.1","0002","SFX_EFHC_0002.run","EFHC_Bot_v1_0_1.zip"))
        self.assertNotIn(worker.SFX,members)
        self.assertIn(sfx+".sig",members)
        compile(worker.SANDBOX,"<sandbox>","exec")
        receipt={k:candidate[k] for k in ("claim","signed_sha256","signed_size","sfx_sha256","sfx_bytes","manifest_sha256","inner_zip_sha256","inner_zip_bytes","fingerprint","source_sha","version","series")}
        receipt.update(status="SIGNED_CANDIDATE_VERIFIED",extract="PASS",inner_verify="PASS",inspect="PASS",runtime="NOT_RUN",publication="NOT_PUBLISHED",signature_sha256="d"*64,keyring_sha256="e"*64)
        self.assertIn("BRIDGE_SIGNED_VERIFY_PASS",verified_result(receipt,candidate))
        with self.assertRaises(ValueError):verified_result(dict(receipt,series="0001"),candidate)
        for invalid in (dict(original,version="1.0.1"),dict(candidate,series="../x"),dict(candidate,version="01.0.1"),dict(candidate,series="0000")):
            with self.assertRaises(ValueError):worker.config(json.dumps(invalid))
            with self.assertRaises(ValueError):signer.release_names(invalid)


if __name__=="__main__":unittest.main()
