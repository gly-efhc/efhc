"""AdsGram diagnostic output contracts; no database or network execution."""
import ast
import hashlib
import json
import unittest
from bridge.release_adsgram_attempt_diagnose import PROBE,OBSERVE,PACK,decode_result


class AdsGramAttemptReadOnlyTest(unittest.TestCase):
    def test_probe_compiles_and_uses_read_only_transaction(self):
        compile(PROBE,"<probe>","exec")
        compile(OBSERVE,"<observe>","exec")
        self.assertIn("readonly=True",PROBE)
        self.assertIn("conn.rollback()",PROBE)
        self.assertNotIn("conn.commit()",PROBE)
        self.assertIn("client_failure",PROBE)
        self.assertIn("READ_BLOCKED",OBSERVE)
        self.assertIn("EFHC_ADSGRAM_PROBE",PROBE)
        self.assertIn("jsonb_typeof",PROBE)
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

    def test_transport_envelope_preserves_latest_failure_under_cap(self):
        namespace={"json":json}
        exec(compile(PACK,"<pack>","exec"),namespace)
        failure={"event":"client_failure","reason":"SDK_LOAD_FAILED","at":"2027-01-02T14:24:00Z"}
        sessions=[{"status":"loading","latest_failure_event":failure,
            "events":[{"fixture":hashlib.sha256(f"{i}:{j}".encode()).hexdigest()} for j in range(50)]}
            for i in range(8)]
        encoded=json.dumps(namespace["pack_result"]({"status":"READ_OK","recent":sessions}),separators=(",",":")).encode()
        self.assertLess(len(encoded),4096)
        recovered=decode_result(encoded)
        self.assertTrue(recovered["bounded_history"])
        self.assertEqual(recovered["recent"][0]["latest_failure_event"],failure)
        with self.assertRaises(ValueError):
            decode_result(json.dumps({"encoding":"zlib-base64","payload":"A"*3501}))

    def test_new_generation_and_categorical_callback_evidence(self):
        self.assertIn("2027-01-02T15:17:19.487Z",PROBE)
        self.assertIn("metadata_json->>'sdk_stage'",PROBE)
        self.assertIn("provider_event_id IS NOT NULL",PROBE)
        self.assertIn("postback_received",PROBE)
        self.assertIn("ad_provider_claims",PROBE)
        self.assertIn("b018e1a6010b3d07ba5cc783",OBSERVE)
        self.assertIn('C["series"]+"-"+SDK_PUBLIC_HEAD[:12]',OBSERVE)
        self.assertIn('receipt.get("pages_sha")!=SDK_PAGES_SHA',OBSERVE)
        self.assertIn("receipt.get(\"candidate_image\")!=frontend[\"image\"]",OBSERVE)
        self.assertNotIn("SELECT provider_event_id,",PROBE)
