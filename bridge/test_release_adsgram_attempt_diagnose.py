"""AdsGram diagnostic output contracts; no database or network execution."""
import ast
import json
import unittest
from bridge.release_adsgram_attempt_diagnose import PROBE,OBSERVE


class AdsGramAttemptReadOnlyTest(unittest.TestCase):
    def test_probe_compiles_and_uses_read_only_transaction(self):
        compile(PROBE,"<probe>","exec")
        compile(OBSERVE,"<observe>","exec")
        self.assertIn("readonly=True",PROBE)
        self.assertIn("conn.rollback()",PROBE)
        self.assertNotIn("conn.commit()",PROBE)
        self.assertIn("CLIENT_TELEMETRY_EVENTS",PROBE)
        self.assertIn("metadata_json->>'reason'",PROBE)
        self.assertNotIn("secret_config",PROBE)
        self.assertNotIn("global_id",PROBE)

    def test_expected_block_and_unknown_category_are_redacted(self):
        names={"block","category"}
        tree=ast.parse(PROBE)
        namespace={}
        exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names],type_ignores=[]),"<probe-functions>","exec"),namespace)
        self.assertEqual(namespace["block"]("69370"),{"present":True,"expected":True,"numeric":True})
        self.assertEqual(namespace["block"]("not-published"),{"present":True,"expected":False,"numeric":False})
        self.assertEqual(namespace["category"]("private unknown",{"NO_FILL"}),"OTHER")
