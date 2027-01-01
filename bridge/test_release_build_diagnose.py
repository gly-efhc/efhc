"""Isolated bounded build-history classifier, no Docker access."""
import json
import unittest
from bridge import release_build_diagnose as diag
from bridge import release_update_next as update
from bridge import release_apply_recovery as recovery
from bridge.test_release_update_next import fixture


class BuildDiagnoseTest(unittest.TestCase):
    def test_fixed_history_window_and_masked_failure(self):
        c,receipt=fixture()
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"START":diag.START,"END":diag.END,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION}
        prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        compile(prefix+diag.REMOTE,"<build-diagnose>","exec")
        ns={}
        exec(compile(prefix+diag.REMOTE.rsplit("print(json.dumps(diagnose()",1)[0],"<pure>","exec"),ns)
        rows=[{"ID":"frontend-fixture","Name":"frontend","Status":"Error","CreatedAt":"2027-01-01T19:50:12Z"},
              {"ID":"old-build-fixture","Name":"frontend","Status":"Error","CreatedAt":"2027-01-01T18:00:00Z"}]
        self.assertEqual(ns["records"](json.dumps(rows).encode()),[("frontend-fixture","frontend","failed")])
        result=ns["classify"](b"npm run build\nEFHC_RELEASE_PWA_PUBLIC_SOURCE_ROUTE_REVIEW\nraw-secret-not-returned","other")
        self.assertEqual(result,{"kind":"frontend","reason":"PWA_SOURCE_ROUTE_REVIEW","path":"","line":0})
        self.assertNotIn("raw-secret",json.dumps(result))
        self.assertEqual(ns["classify"](b"Type error:\n./src/demo.tsx:12:3\n","frontend")["reason"],"TYPESCRIPT")
        proof={"status":"CONFIRMED","records":{"frontend":1,"backend":0,"other":0},
               "failures":[dict(result,state="failed")],"kernel_oom":False}
        self.assertEqual(diag.validate(proof),proof)
        with self.assertRaises(ValueError):diag.validate(dict(proof,raw="private"))
