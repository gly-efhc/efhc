"""Preflight proof is only source metadata; no financial action."""
import unittest
from bridge import release_adsgram_reward_preflight as preflight

class AdsRewardPreflightTest(unittest.TestCase):
    def test_read_only_proof_and_exact_old_source(self):
        compile(preflight.READ_FILES,"<read-files>","exec")
        compile(preflight.REMOTE,"<preflight>","exec")
        self.assertEqual(len(preflight.FILE_PATHS),3)
        self.assertEqual(preflight.BACKEND_HASHES[2],preflight.SCHEDULER_HASHES[2])
        self.assertNotEqual(preflight.BACKEND_HASHES[:2],preflight.SCHEDULER_HASHES[:2])
        self.assertIn('frontend["image"]!=receipt["candidate_image"]',preflight.REMOTE)
        self.assertIn('current_compiled(frontend["id"])!=MEDIA_CSP',preflight.REMOTE)
        self.assertIn('tuple(row["sha256"] for row in sched)!=SCHEDULER_HASHES',preflight.REMOTE)
        self.assertNotIn("compose_frontend(",preflight.REMOTE)
        self.assertNotIn("provider_postback",preflight.REMOTE)
        self.assertNotIn("SELECT ",preflight.READ_FILES)
        self.assertNotIn("open(path,\"wb\")",preflight.READ_FILES)
