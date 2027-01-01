"""Synthetic post proof failure classification; no network or VPS."""
import subprocess
import unittest
from bridge import release_update_post_diagnose as post
from bridge import release_apply_recovery as recovery
from bridge import release_update_next as update
from bridge.test_release_update_recovery import recovery_fixture


class PostDiagnoseTest(unittest.TestCase):
    def fixture(self):
        c,receipt=recovery_fixture()
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
              "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":"0004","WORKER_SHA":"a"*64}
        prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        compile(prefix+post.REMOTE,"<post-readonly>","exec")
        ns={}
        exec(compile(prefix+post.REMOTE.rsplit("print(json.dumps(diagnose()",1)[0],"<pure>","exec"),ns)
        return ns
    def test_bounded_exact_backup_selection_and_error_redaction(self):
        ns=self.fixture()
        ns["fresh_candidates"]=lambda cutoff:["newest","prior"]
        seen=[]
        def verify(stable,cutoff,archive):
            seen.append(archive)
            if archive=="newest":raise ValueError("backup not exact current release")
            self.assertEqual(stable["db_container"],"live")
            return True
        ns["verify_fresh_backup"]=verify
        self.assertEqual(ns["backup_result"]({"db_container":"prior"},{"db_container":"live"},1),(True,"PASS",2))
        self.assertEqual(seen,["newest","prior"])
        ns["fresh_candidates"]=lambda cutoff:["a","b","c"]
        self.assertEqual(ns["backup_result"]({},{"db_container":"live"},1),(False,"BACKUP_SCAN_BOUND",3))
        self.assertEqual(ns["reason"](ValueError("private text")),"VALUE_INVALID")
        self.assertEqual(ns["reason"](subprocess.CalledProcessError(1,["/usr/bin/gpg","secret"])),"BACKUP_DECRYPT_FAILED")
    def test_complete_pass_requires_all_facts(self):
        report={"status":"PASS","step":"COMPLETE","flags":dict.fromkeys(post.FLAGS,True),"errors":{},"fresh_candidates":1}
        self.assertEqual(post.validate(report),report)
        with self.assertRaises(ValueError):post.validate({**report,"flags":{"native_succeeded":True}})
        with self.assertRaises(ValueError):post.validate({**report,"errors":{"fatal":"private text"}})
