"""Isolated read-only update reconciliation contract."""
import unittest
from bridge import release_update_diagnose as diag
from bridge import release_update_next as update
from bridge import release_apply_recovery as recovery
from bridge.test_release_update_next import fixture


class UpdateDiagnoseTest(unittest.TestCase):
    def test_fixed_remote_compiles_no_mutating_update_call(self):
        c,receipt=fixture()
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION}
        prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        compile(prefix+diag.READONLY,"<isolated-update-diagnose>","exec")
        self.assertNotIn('stage()\nprint',diag.READONLY)
        self.assertNotIn('"command":"submit"',diag.READONLY)

    def test_response_requires_only_fixed_categories(self):
        service={"state":"running","health":"healthy","image":"prior"}
        value={"journal":"RECONCILE_REQUIRED","journal_error":"MUTATION_UNCERTAIN",
               "active":"PRIOR","phase":"FAILED_BEFORE_COMMIT","phase_pair":"TARGET",
               "containers":{name:dict(service) for name in ("db","migrate","backend","scheduler","frontend","proxy")},
               "database":{"schema":"CONFIRMED","revision":"0001","monthly":True,
                           "daily":False,"credentials":False,"tables":61},
               "env":"UNCHANGED","master_present":False,"target_backend_image":False,
               "target_frontend_image":False,"backup":"AUTHENTICATED_MANIFEST"}
        self.assertEqual(diag.validate(value),value)
        with self.assertRaises(ValueError):diag.validate(dict(value,raw="secret"))
        with self.assertRaises(ValueError):diag.validate(dict(value,env="raw-secret"))
        with self.assertRaises(ValueError):diag.validate(dict(value,database={"schema":"UNAVAILABLE","key":"secret"}))
