"""Synthetic TON health diagnostics only; no network, no VPS."""
import json
from datetime import datetime
import tempfile
from pathlib import Path
import unittest
from types import SimpleNamespace
from bridge import release_ton_health_diagnose as diag
from bridge import release_apply_recovery as recovery
from bridge import release_update_next as update
from bridge import release_series_next as series
from bridge import release_series_install as install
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


    def numbered_snapshot(self):
        data=self.snapshot()
        data["toncenter"]=json.loads(json.dumps(data["toncenter"]))
        threshold=int(datetime.fromisoformat(diag.INSTALLED_CONFIRMED_AT).timestamp()*1000)
        for row in data.values():
            row["cooldown_observed_ms"]=threshold-60000
            row["cooldown_until_ms"]=threshold-30000
            row["recent_passes"][0]["admission_closed"]=None
        data["toncenter"]["checked_at"]="2027-01-02T02:45:00+00:00"
        data["toncenter"]["recent_passes"][0]["executed_at"]="2027-01-02T02:45:00+00:00"
        data["toncenter"]["recent_passes"][0]["admission_closed"]=False
        return data

    def test_numbered_redacted_query_and_cutoff(self):
        ns=self.fixture()
        ns["TARGET_NUMBERED"]=True
        data=self.numbered_snapshot()
        calls=[]
        def run(args,**kwargs):
            calls.append((args,kwargs))
            return SimpleNamespace(stdout=json.dumps(data).encode())
        ns["subprocess"]=SimpleNamespace(run=run,DEVNULL=None,PIPE=object())
        self.assertEqual(ns["read_status"]({"db_container":"fixture"}),data)
        sql=calls[0][0][-1]
        for field in ("BEGIN TRANSACTION READ ONLY","ROLLBACK;",
                      "ton.request.admission.","cooldown_observed_ms",
                      "cooldown_until_ms","admission_closed"):
            self.assertIn(field,sql)
        for forbidden in ("INSERT INTO","UPDATE efhc","DELETE FROM","encrypted_api_key",
                          "wallet_address","memo","raw","tx_hash","request_count"):
            self.assertNotIn(forbidden,sql)
        payload=dict(status="READ_OK",providers=data,installed_confirmed_at=diag.INSTALLED_CONFIRMED_AT,
                     observed_at="2027-01-02T02:46:00+00:00",request_counts_measured=False)
        checked=diag.validate_numbered(payload)
        self.assertFalse(checked["providers"]["tonapi"]["checked_after_install"])
        self.assertTrue(checked["providers"]["toncenter"]["checked_after_install"])
        self.assertFalse(checked["providers"]["toncenter"]["cooldown_after_install"])
        self.assertTrue(checked["providers"]["toncenter"]["recent_passes"][0]["executed_after_install"])
        self.assertIs(checked["providers"]["tonapi"]["recent_passes"][0]["admission_closed"],None)
        for extra in ("raw","key","request_count"):
            invalid=self.numbered_snapshot()
            invalid["tonapi"][extra]="not allowed"
            with self.assertRaises(ValueError):diag.validate_status(invalid,True)
        invalid=self.numbered_snapshot()
        invalid["tonapi"]["cooldown_until_ms"]=1
        with self.assertRaises(ValueError):diag.validate_status(invalid,True)
        with self.assertRaises(ValueError):
            diag.validate_numbered(dict(payload,request_counts_measured=True))

    def test_numbered_live_proof_requires_exact_series(self):
        ns=self.fixture()
        c=dict(series.APPROVED_TARGET)
        ns.update(TARGET_NUMBERED=True,C=c,PREVIOUS=series.PRIOR,
            WORKER_SHA=install.NEW_WORKER_SHA,NEW_OP="fixture",
            NEW_REQUEST={"action":"update"},FINGERPRINT=c["fingerprint"])
        row={"request":ns["NEW_REQUEST"],"status":"SUCCEEDED","observed_version":c["version"],
            "observed_release_sha":c["source_sha"],"observed_release_id":"1.0.2.0005","health_ok":True}
        engine=SimpleNamespace(_read_journal=lambda:{"active":None,"operations":{"fixture":row}})
        with self.assertRaisesRegex(ValueError,"numbered receipt"):
            ns["prove_live"](engine)
        row["observed_release_id"]="1.0.2.0006"
        with tempfile.TemporaryDirectory() as path:
            release=Path(path);actual=release/"releases"/row["observed_release_id"]
            actual.mkdir(parents=True)
            (release/"current").symlink_to(actual)
            (actual/"VERSION").write_text(c["version"])
            predecessor={"version":series.PRIOR["version"],"series":series.PRIOR["series"],
                "source_commit":series.PRIOR["source_sha"],"zip_sha256":series.PRIOR["inner_zip_sha256"],
                "manifest_sha256":series.PRIOR["manifest_sha256"],"signer_fingerprint":c["fingerprint"]}
            (actual/"RELEASE_METADATA.json").write_text(json.dumps(dict(
                version=c["version"],series=c["series"],source_commit=c["source_sha"],
                legacy_predecessor=predecessor)))
            packages=release/"packages";packages.mkdir()
            package=packages/("EFHC_Bot_v"+row["observed_release_id"].replace(".","_")+".zip")
            package.write_bytes(b"synthetic package")
            package.with_suffix(".zip.sha256").write_text(c["inner_zip_sha256"]+"  "+package.name+"\n")
            stable={"project":"fixture","db_volume":"volume","db_container":"container"}
            report={**stable,"operation_id":"fixture","artifact_sha256":c["sfx_sha256"],
                    "source_sha":c["source_sha"],"compatible":True}
            ns.update(release=release,safe=lambda _:None,digest=lambda _:c["inner_zip_sha256"],
                      read_metadata=lambda _:report,db_identity=lambda:stable)
            self.assertEqual(ns["prove_live"](engine),stable)
            package.with_suffix(".zip.sha256").write_text("tampered")
            with self.assertRaisesRegex(ValueError,"numbered retained package"):
                ns["prove_live"](engine)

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
