"""Synthetic exact native transition; never invokes a real worker command."""
import json
from pathlib import Path
import tempfile
import unittest
from bridge import vps_worker as native
from bridge import release_native_reconcile as reconcile
from bridge import release_apply_recovery as recovery
from bridge import release_update_next as update
from bridge.test_release_update_recovery import recovery_fixture


class NativeReconcileTest(unittest.TestCase):
    def fixture(self):
        c,receipt=recovery_fixture()
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
              "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":"0004",
              "APPROVAL":"Sentinel_"+"a"*32,"APPLY":False,"WORKER_SHA":"a"*64}
        prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        compile(prefix+reconcile.REMOTE,"<reconcile>","exec")
        ns={}
        exec(compile(prefix+reconcile.REMOTE.rsplit("try:print(json.dumps(main()",1)[0],"<pure>","exec"),ns)
        return ns

    def test_native_transition_retains_original_uncertainty_and_never_replays(self):
        ns=self.fixture()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);state=root/"state";state.mkdir(mode=0o700)
            config=native.Config(target_id=ns["META"]["target_id"],state_dir=state,inbox_dir=root/"inbox",
                 release_home=root/"release",verifier=root/"verifier",keyring=root/"keyring",fingerprint=ns["FINGERPRINT"])
            engine=native.Worker(config,clock=lambda:101.)
            op=update.FAILED_OPERATION
            request={"operation_id":op,"target_id":ns["META"]["target_id"],"action":"update",
                     "release_sha":update.APPROVED_TARGET["source_sha"],"artifact_sha256":update.APPROVED_TARGET["sfx_sha256"]}
            original={"request":request,"request_sha256":native._request_digest(request),
                      "status":"RECONCILE_REQUIRED","error_code":"MUTATION_UNCERTAIN","updated":100.}
            engine._save({"schema":1,"active":op,"operations":{op:original}})
            for path in (engine.lock,engine.execution_lock):path.touch(mode=0o600)
            stable={"proof":True}
            ns.update(root=root,prove=lambda j:(j["operations"][op],stable),safe=lambda *a:None)
            api={"_flock":native._flock}
            self.assertEqual(ns["reconcile"](engine,api),"RECONCILED")
            new=engine._read_journal()
            self.assertIsNone(new["active"])
            self.assertEqual(new["operations"][op],{**original,"status":"FAILED","updated":101.})
            receipt=root/"update-0004-reconciliation.json"
            saved=receipt.read_bytes()
            self.assertEqual(json.loads(saved)["original_record"],original)
            self.assertEqual(ns["reconcile"](engine,api),"ALREADY_RECONCILED")
            self.assertEqual(receipt.read_bytes(),saved)
            self.assertEqual(engine._read_journal(),new)
            ns["APPROVAL"]="Sentinel_"+"b"*32
            with self.assertRaises(ValueError):ns["reconcile"](engine,api)
            self.assertEqual(engine._read_journal(),new)
