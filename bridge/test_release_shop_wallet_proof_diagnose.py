"""Synthetic wallet proof diagnostics only; no network, no VPS."""
import json
import unittest
from types import SimpleNamespace
from bridge import release_shop_wallet_proof_diagnose as diag
from bridge import release_apply_recovery as recovery
from bridge import release_update_next as update
from bridge.test_release_update_recovery import recovery_fixture


class WalletProofDiagnoseTest(unittest.TestCase):
    def fixture(self):
        c,receipt=recovery_fixture()
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
              "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":"0004","WORKER_SHA":"a"*64}
        prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        program=diag.remote_program()
        compile(prefix+program,"<wallet-readonly>","exec")
        ns={}
        exec(compile(prefix+program.rsplit("print(json.dumps(diagnose()",1)[0],"<pure>","exec"),ns)
        return ns

    def test_reads_only_exact_order_and_no_other_owner_details(self):
        ns=self.fixture()
        counts=dict.fromkeys(diag.COUNT_KEYS,0)|{"paid_target_count":1,"payer_present":True}
        calls=[]
        def run(args,**kwargs):
            calls.append((args,kwargs))
            return SimpleNamespace(stdout=json.dumps(counts).encode())
        ns["subprocess"]=SimpleNamespace(run=run,DEVNULL=None,PIPE=object())
        self.assertEqual(ns["read_counts"]({"db_container":"fixture"}),counts)
        self.assertEqual(len(calls),1)
        args,kwargs=calls[0]
        sql=args[-1]
        self.assertIn("BEGIN TRANSACTION READ ONLY",sql)
        self.assertIn("ROLLBACK;",sql)
        self.assertIn("WHERE id=1 AND global_id=88",sql)
        self.assertIn("w.global_id<>t.global_id AND w.wallet_address=t.payer",sql)
        self.assertIn("default_transaction_read_only=on",args[5])
        for keyword in ("INSERT INTO","UPDATE efhc","DELETE FROM","TRUNCATE","COMMIT;"):
            self.assertNotIn(keyword,sql)
        self.assertIs(kwargs["stderr"],None)
        self.assertFalse(any("payer" in key for key in counts if key!="payer_present"))
        self.assertNotIn("wallet_address",counts)

    def test_output_allowlist_rejects_sensitive_keys(self):
        counts=dict.fromkeys(diag.COUNT_KEYS,0)|{"payer_present":False}
        self.assertEqual(diag.validate({"status":"READ_OK","counts":counts})["counts"],counts)
        for extra in ("address","memo","proof","token","key"):
            with self.assertRaises(ValueError):
                diag.validate({"status":"READ_OK","counts":{**counts,extra:"private"}})
        with self.assertRaises(ValueError):
            diag.validate({"status":"READ_OK","counts":{**counts,"own_active_verified":1}})
        with self.assertRaises(ValueError):
            diag.validate({"status":"BLOCKED","reason":"arbitrary private text"})
