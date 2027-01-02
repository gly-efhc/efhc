"""Exact guard overlay template is fail-closed and does not authorize rewards."""
import ast
import hashlib
import json
import unittest
from bridge import release_adsgram_guard_0007 as guard

class AdsGuardControllerTest(unittest.TestCase):
    def test_all_embedded_qualified_blobs_and_disabled_authority(self):
        self.assertEqual(set(guard.PATCHES),set(guard.NEW_BLOBS))
        for path,value in guard.PATCHES.items():
            raw=value.encode("utf8")
            self.assertEqual(hashlib.sha1(("blob "+str(len(raw))).encode()+b"\0"+raw).hexdigest(),guard.NEW_BLOBS[path])
        with self.assertRaises(ValueError):guard.authorize("{}",None)
        compile(guard.REMOTE,"<guard>","exec")

    def test_release_specific_hunks_preserve_offline_and_reject_genesis(self):
        tree=ast.parse(guard.REMOTE)
        definitions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in {"exact_replace","patch_pwa","patch_manager"}]
        ns={}
        exec(compile(ast.Module(body=definitions,type_ignores=[]),"<hunks>","exec"),ns)
        pwa=b"getPwaPublicCacheRevision, isPwaMaintenancePending, requestPwaUpdate\nconst safeForMaintenance = () => !disposed &&\npublic_routes"
        result=ns["patch_pwa"](pwa)
        self.assertIn(b"public_routes",result)
        self.assertIn(b"isPwaAdActive()",result)
        with self.assertRaises(ValueError):ns["patch_manager"](b"ADS_TEST_SDK_REWARD_ENABLED")
        self.assertIn('if frontend_attempted:compose_frontend',guard.REMOTE)
        self.assertIn('("db","scheduler","proxy")',guard.REMOTE)
        self.assertIn('"--pull=false","--network=none"',guard.REMOTE)

    def test_exact_backend_preflight_pins_remain_separate_from_owner_acceptance(self):
        self.assertEqual(guard.BACKEND_FILE_META,(999,999,0o600))
        self.assertEqual(len(guard.BACKEND_FILE_HASHES),2)
        self.assertTrue(guard.BACKEND_IMAGE.startswith("sha256:"))
        self.assertIn("verify_backend_preimage(old_files)",guard.REMOTE)
        with self.assertRaises(ValueError):guard.authorize("{}",None)

    def test_exact_owner_uat_and_release_approval_are_both_required(self):
        proof={"public_head":guard.PUBLIC_HEAD,"pages_build_sha":guard.PAGES_SHA,
            "test_backend_sha":guard.TEST_BACKEND_SHA,"native_pass":True,
            "test_publication_verified":True,"test_lifecycle_verified":True,
            "owner_uat":guard.OWNER_UAT,"owner_acceptance":guard.OWNER_ACCEPTANCE}
        guard.authorize(json.dumps(proof),guard.OWNER_ACCEPTANCE)
        with self.assertRaises(ValueError):
            guard.authorize(json.dumps(dict(proof,owner_uat="wrong")),guard.OWNER_ACCEPTANCE)
        with self.assertRaises(ValueError):
            guard.authorize(json.dumps(proof),"wrong")
