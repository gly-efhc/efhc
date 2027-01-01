"""Offline exact release update compatibility and ENV preservation."""
import base64
import hashlib
import json
import time
import unittest
from bridge import release_update_next as update
from bridge import release_apply as prior
from bridge import release_apply_recovery as recovery


def fixture(additive=True):
    c={"claim":"a"*64,"signed_sha256":"b"*64,"sfx_sha256":"c"*64,
       "manifest_sha256":"d"*64,"inner_zip_sha256":"e"*64,
       "source_sha":"1"*40,"source_tree":"2"*40,"verifier_blob_sha":"3"*40,
       "signed_size":123,"sfx_bytes":124,"inner_zip_bytes":125,
       "fingerprint":prior.FINGERPRINT,"expires_at":int(time.time())+300,
       "version":update.PRIOR_VERSION,"series":"0002"}
    if additive:c.update(update.APPROVED_TARGET)
    receipt={k:v for k,v in c.items() if k not in
             {"source_tree","verifier_blob_sha","expires_at"}}
    receipt.update(status="SIGNED_CANDIDATE_VERIFIED",extract="PASS",inner_verify="PASS",
                   inspect="PASS",runtime="NOT_RUN",publication="NOT_PUBLISHED",
                   keyring_sha256=prior.KEYRING_SHA,
                   signature_sha256=update.APPROVED_SIGNATURE if additive else "f"*64)
    return c,receipt


def remote(additive=True):
    c,receipt=fixture(additive)
    prefix=recovery.constants()
    pins={"C":c,"RECEIPT":receipt,"ADDITIVE":additive,
          "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
          "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION}
    prefix+="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
    namespace={}
    exec(compile(prefix+update.COMMON,"<isolated-update>","exec"),namespace)
    for script in (update.PREPARE,update.START,update.STATUS,update.POST):
        compile(prefix+script,"<isolated-update-operation>","exec")
    return namespace


class ReleaseUpdateNextTest(unittest.TestCase):
    def test_exact_additive_target_and_legacy_contract(self):
        for additive in (True,False):
            c,receipt=fixture(additive)
            self.assertEqual(update.config(json.dumps({"expected":c,"verified":receipt})),(c,receipt))
        c,receipt=fixture()
        for key in ("claim","signed_sha256","source_sha","sfx_sha256",
                    "manifest_sha256","inner_zip_sha256","series"):
            altered=dict(c)
            altered[key]="0003" if key=="series" else "f"*len(c[key])
            altered_receipt=dict(receipt)
            altered_receipt[key]=altered[key]
            with self.assertRaises(ValueError):
                update.config(json.dumps({"expected":altered,"verified":altered_receipt}))
        with self.assertRaises(ValueError):
            update.config(json.dumps({"expected":c,"verified":dict(receipt,signature_sha256="f"*64)}))

    def test_distinct_stage_and_prior_operation_binding(self):
        legacy=remote(False);current=remote(True)
        self.assertNotEqual(legacy["stage_marker"],current["stage_marker"])
        self.assertEqual(current["ACTIVE_VERSION"],update.PRIOR_VERSION)
        self.assertEqual(current["ACTIVE_SOURCE"],update.PRIOR_SOURCE)
        self.assertEqual(current["NEW_OP"],hashlib.sha256(
            ("EFHC-UPDATE:"+update.APPROVED_TARGET["source_sha"]+":"+
             update.APPROVED_TARGET["sfx_sha256"]).encode()).hexdigest()[:32])
        row={"status":"SUCCEEDED","action":"update","release_sha":update.PRIOR_SOURCE,
             "artifact_sha256":update.PRIOR_ARTIFACT,"observed_release_sha":update.PRIOR_SOURCE,
             "observed_version":update.PRIOR_VERSION,"health_ok":True}
        seen=[]
        def result(command,operation):
            seen.append((command["operation_id"],operation));return row
        current["worker_call"]=result
        self.assertTrue(current["prior_update_ok"]())
        self.assertEqual(seen,[(update.PRIOR_OPERATION,update.PRIOR_OPERATION)])
        row["health_ok"]=False
        self.assertFalse(current["prior_update_ok"]())

    def test_env_proof_allows_only_independent_master_addition(self):
        n=remote()
        env=n["env_proof"]; compare=n["env_preserved"]
        base=b"SECRET_KEY='auth-fixture'\nTON_API_KEY='old-ton-api'\n"
        key=base64.urlsafe_b64encode(b"a"*32)
        other=base64.urlsafe_b64encode(b"b"*32)
        field=b"TON_PROVIDER_SECRETS_ENCRYPTION_KEY="
        candidate=base+field+b"'"+key+b"'\n"
        proof=compare(env(base),env(candidate))
        self.assertEqual(proof,{"env_unchanged":False,"env_values_preserved":True,"ton_master_added":True})
        self.assertEqual(compare(env(base+field+b"\n"),env(candidate)),proof)
        self.assertEqual(compare(env(base.rstrip(b"\n")),env(candidate)),proof)
        self.assertEqual(compare(env(candidate),env(candidate)),
                         {"env_unchanged":True,"env_values_preserved":True,"ton_master_added":False})
        for changed in (base,candidate.replace(b"old-ton-api",b"new-ton-api")):
            with self.assertRaises(ValueError):compare(env(base),env(changed))
        with self.assertRaises(ValueError):compare(env(candidate),env(candidate.replace(key,other)))
        with self.assertRaises(ValueError):env(candidate+field+key+b"\n")
        with self.assertRaises(ValueError):env(candidate+b"ADS_SECRETS_ENCRYPTION_KEY="+key+b"\n")
        self.assertNotIn("old-ton-api",json.dumps(env(candidate)))
        self.assertNotIn(key.decode(),json.dumps(env(candidate)))
        legacy=remote(False)
        with self.assertRaises(ValueError):legacy["env_preserved"](env(base),env(candidate))
