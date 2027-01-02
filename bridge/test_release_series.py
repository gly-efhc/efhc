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


    def test_numbered_series_pins_exact_predecessor_and_inner_name(self):
        for series,prior,inner_sha in (("0006","0005",
            "341a332eca5cf685326c0777600cbaaa4a5e5da4f9ad95a4bdc803b4bcf2fbc2"),
            ("0007","0006","2ffe76b511655701a4541c728f743616a4fd34842290115a2c2ef34b61885244")):
            with self.subTest(series=series):
                self._numbered_fixture(series,prior,inner_sha)

    def _numbered_fixture(self,target_series,prior_series,prior_inner_sha):
        with tempfile.TemporaryDirectory() as path:
            bundle = Path(path)
            c = signer_test.ArtifactSignerTest().fixture(bundle)
            legacy = dict(c, version="1.0.2", series="0005")
            # Build the fixture name from independent semantic components;
            # no real versioned archive is added to the repository.
            stem = "_".join(("EFHC", "Bot", "v" + str(1), str(0), str(2)))
            legacy_zip = stem + ".zip"
            numbered_zip = stem + "_" + target_series + ".zip"
            self.assertEqual(signer.release_names(legacy)[3], legacy_zip)
            self.assertEqual(worker.release_names(legacy)[3], legacy_zip)
            c.update(version="1.0.2", series=target_series)
            if target_series=="0007":
                c["migration_class"]="ADDITIVE_APPROVED_TABLES"
            version, series, sfx, zip_name, names = signer.release_names(c)
            self.assertEqual(zip_name, numbered_zip)
            self.assertEqual(worker.release_names(c)[3], zip_name)
            self.assertNotIn(legacy_zip + ".sha256", names)
            (bundle / signer.SFX).rename(bundle / sfx)
            for previous, current in ((signer.SFX, sfx), (signer.ZIP, zip_name)):
                (bundle / (previous + ".sha256")).unlink()
                digest = c["sfx_sha256"] if current == sfx else c["inner_zip_sha256"]
                (bundle / (current + ".sha256")).write_text(
                    digest + "  " + current + "\n", encoding="ascii")
            manifest = json.loads((bundle / "SFX_MANIFEST.json").read_bytes())
            manifest.update(version=version, series=series, zip_name=zip_name,
                            legacy_predecessor=signer.legacy_predecessor(c),
                            update_policy={"database_migration_class":signer.migration_class(c)})
            self.assertEqual(manifest["legacy_predecessor"], worker.legacy_predecessor(c))
            self.assertEqual(manifest["legacy_predecessor"]["zip_sha256"],prior_inner_sha)
            self.assertEqual(manifest["legacy_predecessor"]["series"],prior_series)
            if target_series=="0007":
                self.assertEqual(manifest["legacy_predecessor"]["source_commit"],
                                 "9f22b22bbb2627f68b0b39e7b2bda2c2db53be2a")
                self.assertEqual(manifest["legacy_predecessor"]["manifest_sha256"],
                                 "8c25f988aec4d48067cce5d3efaf51d604c7bd1da82aa779ce98407f19c0745a")
            manifest_path = bundle / "SFX_MANIFEST.json"
            signer_test.json_file(manifest_path, manifest)
            c["manifest_sha256"] = signer.sha(manifest_path)
            evidence = json.loads((bundle / "PACKAGING_EVIDENCE.json").read_bytes())
            evidence.update(version=version, series=series, inner_zip=zip_name,
                            inventory={zip_name: c["inner_zip_sha256"]})
            signer_test.json_file(bundle / "PACKAGING_EVIDENCE.json", evidence)
            provenance = json.loads((bundle / "SOURCE_PROVENANCE.json").read_bytes())
            provenance["build_evidence"] = evidence
            signer_test.json_file(bundle / "SOURCE_PROVENANCE.json", provenance)
            signer.check_bundle(bundle, signer.config(json.dumps(c)))

            # Signed verifier pins the same manifest and sidecar without
            # executing an artifact or accessing a real key.
            (bundle / (sfx + ".sig")).write_bytes(b"synthetic signature")
            (bundle / "RELEASE-trusted.gpg").write_bytes(b"synthetic keyring")
            (bundle / "RELEASE-fingerprint.txt").write_text(c["fingerprint"] + "\n")
            receipt = {"status": "SIGNED_CANDIDATE", "fingerprint": c["fingerprint"],
                       "sfx_sha256": c["sfx_sha256"],
                       "signature_sha256": worker.digest(bundle / (sfx + ".sig")),
                       "keyring_sha256": worker.digest(bundle / "RELEASE-trusted.gpg"),
                       "source_sha": c["source_sha"], "verification": "DETACHED_VALID",
                       "inspect": "AFTER_SIGNATURE_NOT_RUN", "runtime": "NOT_RUN",
                       "publication": "NOT_PUBLISHED", "version": version, "series": series}
            signer_test.json_file(bundle / "SIGNING_EVIDENCE.json", receipt)
            worker.validate_inputs(bundle, c)
            for bad in (
                dict(manifest, series=prior_series),
                dict(manifest, zip_name=legacy_zip),
                dict(manifest, zip_sha256="f" * 64),
                dict(manifest, legacy_predecessor=dict(manifest["legacy_predecessor"],
                                                      zip_sha256="f" * 64)),
                dict(manifest, legacy_predecessor=dict(manifest["legacy_predecessor"],
                                                      source_commit="f" * 40)),
                dict(manifest, legacy_predecessor=dict(manifest["legacy_predecessor"],
                                                      signer_fingerprint="F" * 40)),
                dict(manifest, legacy_predecessor=dict(manifest["legacy_predecessor"],
                                                      manifest_sha256="f" * 64)),
                {key: value for key, value in manifest.items() if key != "legacy_predecessor"},
            ):
                signer_test.json_file(manifest_path, bad)
                pinned = dict(c, manifest_sha256=signer.sha(manifest_path))
                with self.assertRaises(ValueError):
                    signer.check_bundle(bundle, pinned)
                with self.assertRaises(ValueError):
                    worker.validate_inputs(bundle, pinned)


if __name__=="__main__":unittest.main()
