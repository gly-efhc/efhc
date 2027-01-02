"""No mutation or provider calls in AdsGram guard preflight."""
import unittest
from bridge.release_adsgram_guard_preflight import PROBE,REMOTE

class AdsGuardPreflightTest(unittest.TestCase):
    def test_exact_image_file_proof_is_read_only(self):
        compile(PROBE,"<probe>","exec")
        compile(REMOTE,"<observe>","exec")
        self.assertIn("compile(raw,path",PROBE)
        self.assertIn("OLD_BACKEND_BLOBS",REMOTE)
        self.assertIn('backend_files(scheduler["id"],True)',REMOTE)
        self.assertIn('"--network","none"',REMOTE)
        for forbidden in ('docker("tag"','docker("build"','compose_frontend(','compose_backend('):
            self.assertNotIn(forbidden,REMOTE)
