"""Synthetic TON health diagnostics only; no network, no VPS."""
import json
import unittest
from types import SimpleNamespace
from bridge import release_ton_health_diagnose as diag
from bridge import release_apply_recovery as recovery
from bridge import release_update_next as update
from bridge.test_release_update_recovery import recovery_fixture


class TonHealthDiagnoseTest(unittest.TestCase):
    def fixture(self):
        c,receipt=recovery_fixture()
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
              "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":"0004","WORKER_SHA":"a"*64}
        prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        program=diag.remote_program()
        compile(prefix+program,"<ton-health-readonly>","exec")
        ns={}
        exec(compile(prefix+program.rsplit("print(json.dumps(diagnose()",1)[0],"<pure>","exec"),ns)
        return ns


    @staticmethod
    def snapshot():
        row = dict(status="rate_limit",
            checked_at="2027-01-01T16:00:00+00:00",
            health_updated_at="2027-01-01T16:00:00+00:00",
            override_present=True,
            override_updated_at="2027-01-01T15:00:00+00:00",
            failed_slot=1800,failed_slot_updated_at="2027-01-01T16:00:00+00:00",
            recent_passes=[dict(status="partial",
                executed_at="2027-01-01T15:59:00+00:00",duration_sec=12,
                slot="1800",has_head=True,masterchain_error=False,
                wallet_error=True,scan_error=False,coverage_proven=False)])
        return {"tonapi":row,"toncenter":dict(row)}

    def test_read_only_query_uses_only_allowlisted_fields(self):
        ns=self.fixture()
        data=self.snapshot()
        calls=[]
        def run(args,**kwargs):
            calls.append((args,kwargs))
            return SimpleNamespace(stdout=json.dumps(data).encode())
        ns["subprocess"]=SimpleNamespace(run=run,DEVNULL=None,PIPE=object())
        self.assertEqual(ns["read_status"]({"db_container":"fixture"}),data)
        self.assertEqual(len(calls),1)
        args,kwargs=calls[0]
        sql=args[-1]
        self.assertIn("BEGIN TRANSACTION READ ONLY",sql)
        self.assertIn("ROLLBACK;",sql)
        self.assertIn("default_transaction_read_only=on",args[5])
        self.assertIn("ORDER BY executed_at DESC LIMIT 3",sql)
        for text in ("INSERT INTO","UPDATE efhc","DELETE FROM","TRUNCATE",
                     "COMMIT;","encrypted_api_key","revision","api_key",
                     "wallet_address","memo","raw","tx_hash"):
            self.assertNotIn(text,sql)
        self.assertIs(kwargs["stderr"],None)

    def test_response_allowlists_no_secret_or_raw_data(self):
        data=self.snapshot()
        self.assertEqual(diag.validate({"status":"READ_OK","providers":data})["providers"],data)
        for key in ("key","ciphertext","revision","wallet","raw"):
            invalid=self.snapshot()
            invalid["tonapi"][key]="private"
            with self.assertRaises(ValueError):
                diag.validate_status(invalid)
            invalid=self.snapshot()
            invalid["tonapi"]["recent_passes"][0][key]="private"
            with self.assertRaises(ValueError):
                diag.validate_status(invalid)
        for key,value in (("status","private"),("checked_at","private"),
                          ("failed_slot","private"),("override_present","private")):
            invalid=self.snapshot()
            invalid["tonapi"][key]=value
            with self.assertRaises(ValueError):
                diag.validate_status(invalid)
        with self.assertRaises(ValueError):
            diag.validate({"status":"BLOCKED","reason":"private"})
