"""Fixed RELEASE identity aggregate read, no individual records."""
import unittest
from bridge.release_identity_counts import PROBE,REMOTE

class IdentityCountsTest(unittest.TestCase):
    def test_exact_readonly_aggregate_and_unknown_provider_group(self):
        compile(PROBE,"<probe>","exec")
        compile(REMOTE,"<remote>","exec")
        self.assertIn("readonly=True",PROBE)
        self.assertIn("conn.rollback()",PROBE)
        self.assertIn("status='active' AND is_verified IS TRUE",PROBE)
        self.assertIn("count(DISTINCT global_id)",PROBE)
        self.assertIn("ELSE 'other'",PROBE)
        self.assertIn("ton_only",PROBE)
        self.assertIn("ton_with_alternate",PROBE)
        self.assertNotIn("conn.commit()",PROBE)
        self.assertNotIn("SELECT *",PROBE)
