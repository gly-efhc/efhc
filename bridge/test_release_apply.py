"""Fixed first-install control tests; no VPS, secrets or installer."""
import re
import unittest
from bridge import release_apply as a, vps_worker as w


class ApprovedApplyTests(unittest.TestCase):
    def test_exact_approved_operation_and_native_worker(self):
        self.assertEqual(a.OPERATION, "080c9e4ddd85fec0d24cb0a2a9f9874b")
        self.assertEqual(a.REQUEST["action"], "install")
        self.assertEqual(a.REQUEST["release_sha"], a.SOURCE)
        self.assertEqual(a.REQUEST["artifact_sha256"], a.SFX_SHA)
        self.assertTrue(re.fullmatch(w.VERSION, "1.0.0"))
        self.assertTrue(re.fullmatch(w.VERSION, "175.48"))
        self.assertIn("Never resubmit", a.INIT_APPLY)
        self.assertIn("fixed_worker", a.INIT_APPLY)
        for script in (a.INIT_APPLY, a.WORKER_STATUS, a.POST_START,
                       a.POST_STATUS, a.POST_WORK):
            compile(script, "<fixed-script>", "exec")
        self.assertNotIn("env_file.read", a.INIT_APPLY)
        self.assertNotIn("env_file.open", a.INIT_APPLY)
        self.assertIn("--if-free", a.POST_WORK)
        self.assertNotIn('"--apply"', a.POST_WORK)

    def test_generated_db_repair_is_fixed_and_validates_before_replace(self):
        from bridge.release_apply_repair import REPAIR
        compile(REPAIR, "<fixed-db-repair>", "exec")
        self.assertIn('DSN_EMPTY_PASSWORD_INVARIANT_UNPROVEN', REPAIR)
        self.assertIn('NON_DB_LINE_CHANGE_REFUSED', REPAIR)
        self.assertIn('canonical_config(extracted,trial)', REPAIR)
        self.assertLess(REPAIR.index('canonical_config(extracted,trial)'),
                        REPAIR.index('os.replace(trial,env_file)'))
        self.assertIn('owner_values_unchanged', REPAIR)

    def test_recovery_preserves_original_attempt_and_artifact(self):
        from bridge import release_apply_recovery as recovery
        self.assertNotEqual(recovery.OPERATION, a.OPERATION)
        self.assertEqual(recovery.ORIGINAL_OPERATION, a.OPERATION)
        self.assertEqual(recovery.REQUEST["artifact_sha256"], a.SFX_SHA)
        self.assertEqual(recovery.REQUEST["release_sha"], a.SOURCE)
        self.assertIn('"operation_id": ORIGINAL_OPERATION', recovery.INIT_RECOVERY)
        self.assertIn('recovery-worker-state', recovery.INIT_RECOVERY)
        self.assertIn('db-dsn-repair.json', recovery.INIT_RECOVERY)
        self.assertIn('MUTATION_UNCERTAIN', recovery.INIT_RECOVERY)
        self.assertIn('ORIGINAL_STATUS', recovery.INIT_RECOVERY)
        for script in (recovery.INIT_RECOVERY,recovery.WORKER_STATUS,
                       recovery.POST_START,recovery.POST_STATUS,recovery.POST_WORK):
            compile(script,"<fixed-recovery>","exec")

    def test_webhook_reconcile_reads_before_conditional_if_free(self):
        from bridge.release_webhook_reconcile import WEBHOOK_CHECK, SCRIPT
        compile(WEBHOOK_CHECK,"<fixed-webhook-check>","exec")
        compile(SCRIPT,"<fixed-webhook-reconcile>","exec")
        self.assertIn('getWebhookInfo',WEBHOOK_CHECK)
        self.assertNotIn('setWebhook',WEBHOOK_CHECK)
        self.assertIn('FOREIGN_PRESERVED',SCRIPT)
        self.assertIn('"--if-free"',SCRIPT)
        self.assertNotIn('"--apply"',SCRIPT)
        self.assertIn('PREVIOUS_ATTEMPT_NO_RETRY',SCRIPT)

    def test_status_requires_exact_readback(self):
        good = {**a.REQUEST, "status":"SUCCEEDED",
                "observed_release_sha":a.SOURCE, "observed_version":"1.0.0",
                "health_ok":True}
        import json
        self.assertEqual(a.safe_response(json.dumps(good)), good)
        for edit in ({"observed_release_sha":"b"*40},
                     {"observed_version":"1.0"}, {"health_ok":False}):
            with self.assertRaises(ValueError):
                a.safe_response(json.dumps({**good,**edit}))

if __name__ == "__main__":
    unittest.main()
