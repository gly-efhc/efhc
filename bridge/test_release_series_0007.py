"""Synthetic exact approved numbered successor, no production access."""
import hashlib
import json
import time
import unittest

from bridge import release_apply as prior
from bridge import release_apply_recovery as recovery
from bridge import release_update_next as legacy
from bridge import release_series_0007 as target


def fixture():
    c=dict(target.APPROVED_TARGET,expires_at=int(time.time())+300)
    receipt={"status":"SIGNED_CANDIDATE_VERIFIED",**{k:c[k] for k in (
        "claim","signed_sha256","signed_size","sfx_sha256","sfx_bytes","manifest_sha256",
        "inner_zip_sha256","inner_zip_bytes","fingerprint","source_sha","version","series")},
        "signature_sha256":target.APPROVED_SIGNATURE,"keyring_sha256":prior.KEYRING_SHA,
        "extract":"PASS","inner_verify":"PASS","inspect":"PASS","runtime":"NOT_RUN","publication":"NOT_PUBLISHED"}
    return c,receipt


class NumberedSuccessorTest(unittest.TestCase):
    def test_exact_candidate_and_existing_worker(self):
        c,receipt=fixture()
        self.assertEqual(target.configured_candidate(json.dumps({"expected":c,"verified":receipt})),(c,receipt))
        self.assertEqual(hashlib.sha256(recovery.worker_source().encode()).hexdigest(),target.EXPECTED_WORKER)
        for key in ("source_sha","signed_sha256","manifest_sha256","inner_zip_sha256","source_tree","verifier_blob_sha"):
            bad=dict(c,**{key:"f"*len(c[key])})
            with self.assertRaises(ValueError):
                target.configured_candidate(json.dumps({"expected":bad,"verified":receipt}))
        with self.assertRaises(ValueError):
            target.configured_candidate(json.dumps({"expected":c,"verified":dict(receipt,signature_sha256="f"*64)}))

    def test_fixed_remote_scripts_compile_and_prior_numbered_pins(self):
        c,receipt=fixture()
        prefix=target.prefix(c,receipt)
        self.assertIn("PRIOR_VERSION="+repr(target.PRIOR_IDENTITY),prefix)
        self.assertIn("EXPECTED_OLD_WORKER="+repr(target.EXPECTED_WORKER),prefix)
        for part in (target.START,target.STATUS,target.POST,"print(verify_prior())"):
            compile(recovery.constants()+prefix+legacy.COMMON+target.NUMBERED_COMMON+target.FULL_CHECK+part,
                    "<isolated>", "exec")
        self.assertIn('observed_release_id")!=PREVIOUS_IDENTITY',target.READ_ONLY)
        self.assertIn("ADDITIVE_APPROVED_TABLES",target.READ_ONLY)
        self.assertIn('schema_probe(stable)!=baseline',target.START)
        self.assertIn('validate_schema_delta(report["schema_before"],after)',target.POST)

    def test_exact_additive_schema_only(self):
        namespace={}
        exec(compile(target.NUMBERED_COMMON,"<schema-fixture>","exec"),namespace)
        before={"table_count":63,"alembic":["0001"],"queue":None,"other_schema_sha256":"a"*64}
        queue={"columns":19,"checks":11,"indexes":7,"sequence":"efhc_core.ton_verification_jobs_id_seq"}
        after=dict(before,table_count=64,queue=queue)
        namespace["validate_schema_delta"](before,after)
        for bad in (dict(after,table_count=65),dict(after,other_schema_sha256="b"*64),
                    dict(after,alembic=["0002"]),dict(after,queue=dict(queue,checks=10)),
                    dict(after,queue=dict(queue,indexes=6)),dict(after,queue=dict(queue,columns=18))):
            with self.assertRaises(ValueError):
                namespace["validate_schema_delta"](before,bad)

    def test_numbered_runtime_receipt_and_post(self):
        c,_=fixture()
        op=target.operation_id(c["source_sha"],c["sfx_sha256"])
        receipt={"operation_id":op,"target_id":"fixture","status":"SUCCEEDED","action":"update",
            "release_sha":c["source_sha"],"artifact_sha256":c["sfx_sha256"],
            "observed_release_sha":c["source_sha"],"observed_version":c["version"],
            "observed_release_id":target.TARGET_IDENTITY,"health_ok":True}
        self.assertEqual(target.read_result(json.dumps(receipt),c,"fixture"),receipt)
        with self.assertRaises(ValueError):
            target.read_result(json.dumps(dict(receipt,observed_release_id=target.PRIOR_IDENTITY)),c,"fixture")
        proof={"status":"SUCCESS","active_release_id":target.TARGET_IDENTITY,"active_source":c["source_sha"],
            "db_unchanged":True,"env_unchanged":True,"prior_verified_backup":True,"runtime_healthy":True,
            "schema_before":63,"schema_after":64,"other_schema_unchanged":True,"queue_table_verified":True,"frozen_revision":"0001"}
        target.post_proof(proof,c)
        for bad in (dict(proof,schema_after=65),dict(proof,other_schema_unchanged=False),
                    dict(proof,env_unchanged=False),dict(proof,active_release_id=target.PRIOR_IDENTITY)):
            with self.assertRaises(ValueError):
                target.post_proof(bad,c)
