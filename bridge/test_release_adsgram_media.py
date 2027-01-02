"""Focused media overlay source guards, no live deployment."""
import ast
import hashlib
import json
import unittest
from bridge import release_adsgram_media as media
from bridge import release_adsgram_csp_0007 as csp

class AdsMediaControllerTest(unittest.TestCase):
    def test_policy_single_directive_and_exact_authority(self):
        self.assertEqual(media.MEDIA_CSP.replace("; media-src 'self' https: blob:", ""), csp.CSP_AFTER)
        self.assertEqual(media.MEDIA_CSP.count("media-src "),1)
        proof={"public_head":media.PUBLIC_HEAD,"pages_build_sha":media.PAGES_SHA,
            "native_pass":True,"test_publication_verified":True,"owner_acceptance":media.OWNER_ACCEPTANCE}
        media.authorize(json.dumps(proof),media.OWNER_ACCEPTANCE)
        with self.assertRaises(ValueError):media.authorize("{}",None)
        with self.assertRaises(ValueError):media.authorize(json.dumps(proof),"wrong")
        with self.assertRaises(ValueError):media.authorize(json.dumps(dict(proof,native_pass=False)),media.OWNER_ACCEPTANCE)
        with self.assertRaises(ValueError):media.authorize(json.dumps(dict(proof,pages_build_sha="wrong")),media.OWNER_ACCEPTANCE)
        compile(media.REMOTE,"<media>","exec")

    def test_source_hunks_exact_and_reject_changed_predecessors(self):
        tree=ast.parse(media.REMOTE)
        definitions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in {
            "exact_replace","pin_sha","patch_media_config","patch_producer"}]
        config=b'          "img-src \'self\' data: blob: https:",\n'
        updated=config+b'          "media-src \'self\' https: blob:",\n'
        producer=b'for(const file of ["package-lock.json","serwist.config.mjs"]){}'
        changed=b'for(const file of ["package-lock.json","next.config.js","serwist.config.mjs"]){}'
        digest=lambda v:hashlib.sha256(v).hexdigest()
        ns={"hashlib":hashlib,"OLD_CONFIG_SHA":digest(config),"MEDIA_CONFIG_SHA":digest(updated),
            "PRODUCER_BEFORE":digest(producer),"PRODUCER_AFTER":digest(changed)}
        exec(compile(ast.Module(body=definitions,type_ignores=[]),"<hunks>","exec"),ns)
        self.assertEqual(ns["patch_media_config"](config),updated)
        self.assertEqual(ns["patch_producer"](producer),changed)
        with self.assertRaises(ValueError):ns["patch_media_config"](config+b"dirty")
        with self.assertRaises(ValueError):ns["patch_producer"](producer+b"dirty")

    def test_frontend_only_runtime_and_rollback(self):
        self.assertNotIn("compose_backend(",media.REMOTE)
        self.assertIn("wait_runtime(active,env,project,baseline,volume,env_hash,built,MEDIA_CSP)",media.REMOTE)
        self.assertIn("wait_runtime(active,env,project,baseline,volume,env_hash,PRIOR_IMAGE,OLD_POLICY)",media.REMOTE)
        self.assertIn("verify_derived(built,previous)",media.REMOTE)
        self.assertIn("verify_new_runtime(built)",media.REMOTE)
        self.assertIn("patch_producer(producer.read_bytes())",media.REMOTE)
