"""Synthetic audit/route attribution only; no VPS, tokens or file downloads."""
import json
import unittest
from types import SimpleNamespace
from bridge import release_backup_attempt_diagnose as diag
from bridge import release_apply_recovery as recovery
from bridge import release_series_next as series
from bridge import release_series_install as install
from bridge import release_ton_health_diagnose as health


class BackupAttemptDiagnoseTest(unittest.TestCase):
    def fixture(self):
        c=dict(series.APPROVED_TARGET)
        pins={"C":c,"RECEIPT":{},"ADDITIVE":False,"RECOVERY":False,
              "PRIOR_VERSION":series.PRIOR["version"],"PRIOR_SOURCE":series.PRIOR["source_sha"],
              "PRIOR_ARTIFACT":series.PRIOR["sfx_sha256"],"PRIOR_OPERATION":"a"*32,
              "WORKER_SHA":install.NEW_WORKER_SHA,"TARGET_NUMBERED":True,
              "PREVIOUS":series.PRIOR,"INSTALLED_CONFIRMED_AT":health.INSTALLED_CONFIRMED_AT}
        prefix=recovery.constants()+"".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        program=diag.remote_program()
        compile(prefix+program,"<backup-attempt-readonly>","exec")
        ns={}
        exec(compile(prefix+program.rsplit("print(json.dumps(observe_attempts()",1)[0],
                     "<pure-backup-attempt>","exec"),ns)
        return ns

    def test_exact_audit_windows_no_actor_or_metadata(self):
        ns=self.fixture();calls=[]
        rows={w:{"export_count":1,"job_count":0,
                 "export_times":["2027-01-02T02:38:00+00:00"]} for w in diag.WINDOWS}
        def call(args,**kwargs):
            calls.append(args)
            return json.dumps(rows).encode()
        ns["cmd"]=call
        self.assertEqual(ns["audit_counts"]({"db_container":"fixture"}),rows)
        args=calls[0];sql=args[-1]
        for required in ("BEGIN TRANSACTION READ ONLY","ROLLBACK",
                         "backup_export_requested","backup_job_requested",
                         "2027-01-01T22:26:00Z","2027-01-02T02:33:48Z"):
            self.assertIn(required,sql)
        for forbidden in ("actor_global_id","admin_id","details_json","target_id",
                          "user_agent","INSERT INTO","UPDATE ","DELETE FROM"):
            self.assertNotIn(forbidden,sql)
        self.assertIn("default_transaction_read_only=on",args[5])

    def test_redacted_log_routes_and_unattributed_are_distinct(self):
        ns=self.fixture()
        raw=(
            "00:00 | INFO | EFHC Bot | uvicorn.access | rid= - | POST /api/admin/backups/download-ticket 403\n"
            "00:01 | INFO | EFHC Bot | uvicorn.access | rid= - | GET /admin/access 200\n"
            "00:02 | INFO | EFHC Bot | uvicorn.access | rid= - | GET /api/admin/backups/jobs/{job_id} 200\n"
            "00:03 | INFO | EFHC Bot | uvicorn.access | rid= - | HEAD <unknown> 405\n"
            "00:04 | INFO | EFHC Bot | uvicorn.access | rid= - | GET /api/admin/backups/export-download?download_token=SECRET 200\n"
            "00:05 | WARNING | BACKUP_AUDIT_UNAVAILABLE\n"
        ).encode()
        n,requests,unknown,errors=ns["summarize_lines"](raw)
        self.assertEqual(n,6)
        self.assertEqual(requests[("ticket","POST",403)],1)
        self.assertEqual(requests[("admin_access","GET",200)],1)
        self.assertEqual(requests[("job_status","GET",200)],1)
        self.assertEqual(unknown[("HEAD",405)],1)
        self.assertEqual(errors["BACKUP_AUDIT_UNAVAILABLE"],1)
        self.assertNotIn("SECRET",repr((requests,unknown,errors)))

    def test_head_probe_no_capability_or_body(self):
        ns=self.fixture();calls=[]
        def call(args,**kwargs):
            calls.append(args)
            return b"HTTP/2 405\r\nallow: GET\r\nx-request-id: secret-test-id\r\nlocation: https://secret.invalid/token\r\n\r\n"
        ns["cmd"]=call
        row=ns["header_probe"]("fixture.invalid","/api/admin/backups/export-download")
        self.assertEqual(row,{"status":405,"allow_get":True,"allow_post":False,
            "request_id_present":True,"json_content":False,"redirect":True})
        self.assertIn("--head",calls[0])
        self.assertNotIn("download_token",repr(calls[0]))
        self.assertNotIn("secret",json.dumps(row))

    def test_reply_rejects_private_metadata(self):
        data={"status":"READ_OK","observed_at":"2027-01-02T05:12:00+00:00",
            "audit":{w:{"export_count":1,"job_count":0,
                "export_times":["2027-01-02T02:38:00+00:00"]} for w in diag.WINDOWS},
            "logs":None,"served_route":None}
        self.assertEqual(diag.validate(data),data)
        bad=json.loads(json.dumps(data))
        bad["audit"]["installed_0006"]["actor_global_id"]=88
        with self.assertRaises(ValueError):diag.validate(bad)
