"""Synthetic shape, read-only SQL and .007 fixed program proof; no live calls."""
import copy
import json
import unittest
from bridge import release_ton_coverage_0007_diagnose as diag

class NumberedCoverageQueueTest(unittest.TestCase):
    def test_fixed_readonly_queries_and_remote_compile(self):
        sql=diag.coverage_sql()
        for query in (sql,diag.QUEUE_SQL):
            self.assertIn("BEGIN TRANSACTION READ ONLY;",query)
            self.assertIn("ROLLBACK;",query)
            for command in ("UPDATE efhc","INSERT INTO","DELETE FROM","TRUNCATE ","ALTER TABLE"):
                self.assertNotIn(command,query)
        self.assertIn("ORDER BY executed_at DESC,id DESC LIMIT 3",sql)
        self.assertIn("payload->>'kind'='sdk_runtime_pass'",sql)
        self.assertIn("payload->>'network'='mainnet'",sql)
        self.assertIn(diag.INSTALLED_CONFIRMED_AT,sql)
        self.assertIn(diag.INSTALLED_CONFIRMED_AT,diag.QUEUE_SQL)
        self.assertIn("efhc_core.ton_verification_jobs",diag.QUEUE_SQL)
        self.assertIn("provider_attested_windows",sql)
        self.assertIn("accounting,unresolved",sql)
        self.assertIn("historical_wallet_binding_error",sql)
        self.assertIn("wallet_address,address",sql)
        self.assertIn("snapshot_utime",sql)
        self.assertIn("exotic or levelled cell in ordinary commitment",sql)
        self.assertNotIn("reference",diag.QUEUE_SQL)
        self.assertNotIn("lease_token",diag.QUEUE_SQL)
        self.assertNotIn("payload",diag.QUEUE_SQL.split("), latest AS",1)[0])
        self.assertEqual(diag.series.APPROVED_TARGET["series"],"0007")
        compile(diag.remote_program(),"<read-only-coverage-queue-0007>","exec")

    def fixture(self):
        stamp="2027-01-02T14:01:00+00:00"
        old="2027-01-02T13:45:00+00:00"
        progress={"window_seconds":2700,"has_cursor":True,"has_coverage":False,
                  "revision":1,"window_start":1798890000,"window_end":1798892700,
                  "covered_until":None,"last_completed_slot":None}
        item=dict.fromkeys(diag.PASS_FIELDS)
        item.update(executed_at=stamp,duration_sec=62,status="partial",
                    coverage_proven=False,admission_closed=True,
                    wallet_efhc_shape="scoped_wallet_present",wallet_usdt_shape="absent",
                    native_count=10,native_reason="page_budget",
                    jetton_count=0,jetton_reason="end_of_history",recent_status="partial")
        proof=dict.fromkeys(diag.ASSET_PROOF_FIELDS)
        proof.update(present=True,anchor_present=True,zero_proof_present=False,accounting_present=True,
                     matched_count=2,unresolved_count=1,accounted_count=2,accounting_unresolved_count=1,
                     accounted_matches=True,candidate_present=True,binding_present=False,
                     node_anchor_present=True,candidate_kind="node_reported_state_unverified",
                     candidate_authenticated=False,candidate_scope_match=True,
                     binding_error="historical Jetton wallet owner/master mismatch",
                     node_state="active",node_last_positive=True,node_anchor_scope_match=True)
        item["asset_proof"]={asset:copy.deepcopy(proof) for asset in ("native","EFHC","USDT")}
        coverage={"status":"READ_OK","observed_at":stamp,
            "installed_confirmed_at":diag.INSTALLED_CONFIRMED_AT,
            "providers":{"tonapi":{"passes":[item],"current_progress":{"native":progress,"jetton":progress}},
                         "toncenter":{"passes":[],"current_progress":{}}},
            "request_counts_measured":False,"exact_exception_text_stored":False}
        queue={"observed_at":stamp,"queue":[{"provider":"tonapi","kind":"provider_history",
            "pending":1,"due_now":1,"leased":0,"expired_lease":0,"done":0,
            "next_due":stamp,"last_activity":stamp,"last_done":None,"max_attempts":2}],
            "http":[{"provider":"tonapi","technical_outcome":"completed","response_class":"2xx",
                "n":10,"last_response":stamp,"min_interval_ms":2000}],
            "latest_ui":[{"task_name":"ton_sdk_candidate_toncenter","status":"partial",
                "executed_at":old,"coverage_proven":False,"last_verified_at":None}],
            "credentials":[{"provider":p,"status":"working","checked_at":stamp,"updated_at":stamp}
                for p in ("tonapi","toncenter")],
            "positive_discovery":{"target":1798892700,"start":1798890000,
                                  "end":1798892700,"updated_at":stamp}}
        return {"status":"READ_OK","coverage":coverage,"queue_evidence":queue,"http_retention_hours":48,"failures":{}}

    def test_aggregates_and_stale_ui_shape(self):
        value=self.fixture()
        self.assertEqual(diag.validate_result(value),value)

    def test_rejects_raw_reference_unknown_reason_and_http_interval(self):
        for row,field,item in (
            ("queue","reference","sensitive data"),
            ("http","min_interval_ms",1000),
            ("latest_ui","status","secret value"),
        ):
            value=copy.deepcopy(self.fixture())
            value["queue_evidence"][row][0][field]=item
            with self.assertRaises(ValueError):diag.validate_result(value)
        value=self.fixture()
        value["coverage"]["providers"]["tonapi"]["passes"][0]["wallet_efhc_error"]="secret value"
        with self.assertRaises(ValueError):diag.validate_result(value)
        value=self.fixture()
        value["coverage"]["providers"]["tonapi"]["passes"][0]["asset_proof"]["USDT"]["account"]="confidential"
        with self.assertRaises(ValueError):diag.validate_result(value)
        value=self.fixture()
        value["coverage"]["providers"]["tonapi"]["passes"][0]["asset_proof"]["USDT"]["binding_error"]="confidential upstream value"
        with self.assertRaises(ValueError):diag.validate_result(value)
        value=self.fixture()
        value["coverage"]["providers"]["tonapi"]["passes"][0]["asset_proof"]["USDT"]["candidate_scope_match"]="confidential"
        with self.assertRaises(ValueError):diag.validate_result(value)

    def test_wire_roundtrip_with_six_passes_and_strict_ssh_limit(self):
        value=self.fixture()
        row=value["coverage"]["providers"]["tonapi"]
        row["passes"]=[copy.deepcopy(row["passes"][0]) for _ in range(3)]
        value["coverage"]["providers"]["toncenter"]=copy.deepcopy(row)
        plaintext=json.dumps(value,separators=(",",":")).encode("ascii")
        self.assertGreater(len(plaintext),4096)
        raw=json.dumps(diag.encode_wire(value),separators=(",",":")).encode("ascii")
        self.assertLessEqual(len(raw),4096)
        self.assertEqual(diag.decode_wire(raw),value)
        with self.assertRaises(ValueError):diag.decode_wire(b"x"*4097)

    def test_stage_classification_never_exposes_details(self):
        value=diag.failure("LIVE_IDENTITY",ValueError("numbered metadata"))
        self.assertEqual(value,{"phase":"LIVE_IDENTITY","exception":"ValueError","reason":"ACTIVE_METADATA","sqlstate":None})
        value=diag.failure("COVERAGE_SQL",ValueError("secret raw error"),"42703")
        self.assertEqual(value["reason"],"OTHER")
        self.assertEqual(value["sqlstate"],"42703")
        self.assertNotIn("secret",json.dumps(value))
        data=self.fixture()
        data["coverage"]=None
        data["failures"]={"coverage":value}
        data["status"]="READ_PARTIAL"
        self.assertEqual(diag.validate_result(data),data)
        blocked={"status":"BLOCKED","failure":diag.failure("TRANSPORT",ValueError("output limit"))}
        self.assertEqual(diag.decode_wire(json.dumps(diag.encode_wire(blocked)).encode()),blocked)

    def test_signed_zero_reason_codes_only_in_usdt_field(self):
        self.assertEqual(len(diag.ZERO_CODES),33)
        self.assertIn("masterchain_interval_budget", diag.ZERO_CODES)
        self.assertIn("window_block_budget", diag.ZERO_CODES)
        self.assertNotIn("raw provider error", diag.ZERO_CODES)
        for code in sorted(diag.ZERO_CODES):
            value=self.fixture()
            item=value["coverage"]["providers"]["tonapi"]["passes"][0]
            item["historical_zero_error"]=code
            self.assertEqual(diag.validate_result(value),value)
            self.assertIn("'"+code+"'",diag.coverage_sql())
        value=self.fixture()
        item=value["coverage"]["providers"]["tonapi"]["passes"][0]
        item["historical_zero_error"]="raw arbitrary upstream details"
        with self.assertRaises(ValueError):diag.validate_result(value)
        item["historical_zero_error"]="window_block_budget"
        item["native_scan_error"]="window_block_budget"
        with self.assertRaises(ValueError):diag.validate_result(value)

    def test_positive_discovery_checkpoint_without_references(self):
        value=self.fixture()
        self.assertEqual(diag.validate_result(value),value)
        value["queue_evidence"]["positive_discovery"]=None
        self.assertEqual(diag.validate_result(value),value)
        value=self.fixture()
        value["queue_evidence"]["positive_discovery"]["start"]=1798899999
        with self.assertRaises(ValueError):diag.validate_result(value)

if __name__=="__main__":
    unittest.main()
