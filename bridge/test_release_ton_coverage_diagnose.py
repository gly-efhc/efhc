"""Synthetic shape and fixed query proof; no database, network or wallet data."""
import copy
import unittest
from bridge import release_ton_coverage_diagnose as diag


class CoverageDiagnoseTest(unittest.TestCase):
    def test_fixed_readonly_query_and_remote_compile(self):
        sql=diag.coverage_sql()
        self.assertIn("BEGIN TRANSACTION READ ONLY;",sql)
        self.assertIn("ROLLBACK;",sql)
        self.assertIn("ORDER BY executed_at DESC LIMIT 3",sql)
        self.assertIn("encode(sha256(convert_to(l.doc->>'wallet','UTF8')),'hex')",sql)
        projection=sql.split("summaries AS (",1)[1].split("latest AS",1)[0]
        self.assertNotIn("'wallet',",projection)
        self.assertNotIn("'api_key',",projection)
        self.assertNotIn("'response',",projection)
        self.assertNotIn("doc->>'wallet'",projection)
        self.assertNotIn("UPDATE efhc",sql)
        compile(diag.remote_program(),"<read-only-coverage>","exec")

    def test_validated_categorical_evidence_never_returns_raw_exception(self):
        item=dict.fromkeys(diag.PASS_FIELDS)
        item.update(executed_at="2027-01-02T03:01:03+00:00",
                    duration_sec=62,status="partial",coverage_proven=False,
                    admission_closed=False,wallet_efhc_shape="scoped_wallet_present",
                    wallet_usdt_shape="absent",wallet_usdt_error="JettonWalletNotIndexed",
                    historical_zero_error="ValueError",native_count=10,
                    native_reason="end_of_history",jetton_count=0,
                    jetton_reason="end_of_history",recent_status="partial")
        progress={"window_seconds":86400,"has_cursor":False,"has_coverage":False,"revision":0}
        row={"passes":[item],"current_progress":{"native":progress,"jetton":progress}}
        value={"status":"READ_OK","observed_at":"2027-01-02T03:02:00+00:00",
               "installed_confirmed_at":diag.INSTALLED_CONFIRMED_AT,
               "providers":{"tonapi":row,"toncenter":{"passes":[],"current_progress":{}}},
               "request_counts_measured":False,"exact_exception_text_stored":False}
        self.assertEqual(diag.validate_coverage(value),value)
        bad=copy.deepcopy(value)
        bad["providers"]["tonapi"]["passes"][0]["wallet_usdt_error"]="raw confidential value"
        with self.assertRaises(ValueError):diag.validate_coverage(bad)
        bad=copy.deepcopy(value)
        bad["providers"]["tonapi"]["passes"][0]["wallet"]="never allowed"
        with self.assertRaises(ValueError):diag.validate_coverage(bad)
