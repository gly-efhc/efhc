"""Fresh AdsGram build controller contracts, no Docker/SSH."""
import ast
import hashlib
import json
import unittest
from bridge import release_adsgram_sdk_0007 as sdk

class FreshAdsGramBuildTest(unittest.TestCase):
    def test_exact_payload_hashes_and_publication_pin(self):
        self.assertEqual(set(sdk.PATCHES),set(sdk.NEW_BLOBS))
        for path,value in sdk.PATCHES.items():
            raw=value.encode("utf8")
            actual=hashlib.sha1(("blob "+str(len(raw))).encode()+b"\0"+raw).hexdigest()
            self.assertEqual(actual,sdk.NEW_BLOBS[path])
        with self.assertRaises(ValueError):sdk.authorized("{}",sdk.csp.APPROVAL)
        if sdk.PAGES_SHA:
            sdk.authorized(json.dumps({"public_head":sdk.PUBLIC_HEAD,"pages_build_sha":sdk.PAGES_SHA,
                "native_pass":True,"test_publication_verified":True}),sdk.csp.APPROVAL)
        compile(sdk.REMOTE,"<sdk-remote>","exec")

    def test_exact_base_and_complete_output_replace(self):
        tree=ast.parse(sdk.REMOTE)
        nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="sdk_recipe"]
        ns={"ROLLBACK_TAG":"efhc-frontend:adsgram-sdk-pre-"+"a"*12}
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"<recipe>","exec"),ns)
        recipe=ns["sdk_recipe"]().decode()
        self.assertEqual(recipe.count("FROM "+ns["ROLLBACK_TAG"]),2)
        self.assertIn("npm ci --include=dev --ignore-scripts",recipe)
        self.assertIn("RUN --network=none",recipe)
        self.assertIn("npm run build",recipe)
        self.assertIn("node pwa/build-release-pwa.mjs",recipe)
        self.assertIn("RUN rm -rf /app/frontend/.next /app/frontend/public",recipe)
        self.assertTrue(recipe.endswith("USER node\n"))
        self.assertNotIn("COPY --from=build --chown=node:node /app/frontend/node_modules",recipe)
        self.assertIn("image_config(image)!=image_config(PRIOR_IMAGE)",sdk.REMOTE)
        self.assertIn("len(after)!=len(before)+4",sdk.REMOTE)
        self.assertIn('"--network","none"',sdk.REMOTE)
        self.assertIn('record.get("status")!="READY"',sdk.REMOTE)
