"""Offline predicate classification; no actual staging or remote call."""
import json
import subprocess
import unittest
import unittest.mock
from bridge import release_recovery_diagnose as diag
from bridge import release_update_next as update
from bridge import release_apply_recovery as recovery
from bridge.test_release_update_recovery import recovery_fixture


class RecoveryDiagnoseTest(unittest.TestCase):
    def test_fixed_readonly_probe_and_no_raw_failure(self):
        c,receipt=recovery_fixture()
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
              "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":update.APPROVED_TARGET["series"]}
        prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        compile(prefix+diag.REMOTE,"<recovery-readonly>","exec")
        ns={}
        exec(compile(prefix+diag.REMOTE.rsplit("print(json.dumps(preflight_readonly()",1)[0],"<pure>","exec"),ns)
        self.assertEqual(ns["error_code"](ValueError("prior runtime changed")),"PRIOR_RUNTIME_CHANGED")
        self.assertEqual(ns["error_code"](subprocess.CalledProcessError(1,["/usr/bin/docker","exec","secret"])),"DB_PROBE_FAILED")
        self.assertEqual(ns["error_code"](ValueError("secret")),"VALUE_INVALID")
        proof={"status":"BLOCKED","step":"RECOVERY_GUARD","reason":"PRIOR_RUNTIME_CHANGED",
               "flags":{"initial":True,"prior":True},"marker":{"db_volume":True,"db_container":False}}
        self.assertEqual(diag.validate(proof),proof)
        self.assertNotIn("secret",json.dumps(proof))
        with self.assertRaises(ValueError):diag.validate(dict(proof,raw="secret"))

        op=update.FAILED_OPERATION
        request={"operation_id":op,"target_id":ns["META"]["target_id"],"action":"update",
                 "release_sha":update.APPROVED_TARGET["source_sha"],"artifact_sha256":update.APPROVED_TARGET["sfx_sha256"]}
        row={"request":request,"status":"RECONCILE_REQUIRED","error_code":"MUTATION_UNCERTAIN","updated":10.0}
        state={"schema":1,"active":op,"operations":{op:row}}
        flags=ns["active_journal_flags"](state)
        self.assertTrue(all(flags[k] for k in ("active_failed","active_reconcile_required","active_mutation_uncertain",
                        "journal_consistent","failed_request_exact","new_operation_absent")))
        self.assertFalse(flags["active_timeout_elapsed"])
        self.assertFalse(ns["active_journal_flags"]({**state,"active":None})["journal_consistent"])
        with unittest.mock.patch.object(ns["subprocess"],"run",return_value=subprocess.CompletedProcess([],0,
                b"LoadState=not-found\nActiveState=inactive\nSubState=dead\n",b"")):
            self.assertEqual(ns["unit_flags"](op),{"unit_known":True,"unit_quiescent":True})
