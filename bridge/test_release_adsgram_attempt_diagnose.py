"""AdsGram diagnostic output contracts; no database or network execution."""
import ast
import hashlib
import json
import unittest
from bridge.release_adsgram_attempt_diagnose import PROBE,OBSERVE,PACK,decode_result,MEDIA_PROBE,MEDIA_CUTOFF,media_observe_source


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
        sessions=[{"status":"loading","latest_failure_event":failure,"latest_lifecycle_event":{"sdk_lifecycle":{"started":True}},
            "events":[{"fixture":hashlib.sha256(f"{i}:{j}".encode()).hexdigest()} for j in range(50)]}
            for i in range(8)]
        encoded=json.dumps(namespace["pack_result"]({"status":"READ_OK","recent":sessions}),separators=(",",":")).encode()
        self.assertLess(len(encoded),4096)
        recovered=decode_result(encoded)
        self.assertTrue(recovered["bounded_history"])
        self.assertEqual(recovered["recent"][0]["latest_failure_event"],failure)
        self.assertTrue(recovered["recent"][0]["latest_lifecycle_event"]["sdk_lifecycle"]["started"])
        with self.assertRaises(ValueError):
            decode_result(json.dumps({"encoding":"zlib-base64","payload":"A"*3501}))

    def test_new_generation_and_categorical_callback_evidence(self):
        self.assertIn("2027-01-02T16:56:02Z",PROBE)
        self.assertIn("metadata_json->>'sdk_stage'",PROBE)
        self.assertIn("provider_event_id IS NOT NULL",PROBE)
        self.assertIn("postback_received",PROBE)
        self.assertIn("ad_provider_claims",PROBE)
        self.assertIn("eb3e8c00e1eb362b4ff73eb5",OBSERVE)
        self.assertIn('C["series"]+"-"+GUARD_PUBLIC_HEAD[:12]',OBSERVE)
        self.assertIn('receipt.get("pages_sha")!=GUARD_PAGES_SHA',OBSERVE)
        self.assertIn("receipt.get(\"candidate_frontend\")!=frontend[\"image\"]",OBSERVE)
        self.assertNotIn("SELECT provider_event_id,",PROBE)

    def test_lifecycle_view_returns_only_bounded_categorical_fields(self):
        tree=ast.parse(PROBE);namespace={}
        exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="lifecycle_view"],type_ignores=[]),"<lifecycle>","exec"),namespace)
        value={"source":"adsgram_sdk","elapsed_ms":63290,"started":True,"sdk_error_event":False,
            "media_csp_blocked":False,"sdk_skip_event":False,"sdk_reward_event":True,
            "state":"destroy","done":True,"error":False}
        self.assertEqual(namespace["lifecycle_view"]({**value,"raw_url":"private"}),value)
        self.assertIsNone(namespace["lifecycle_view"]({**value,"elapsed_ms":180001}))
        self.assertIsNone(namespace["lifecycle_view"]({**value,"state":"unknown"}))
        self.assertIn('receipt.get("candidate_backend")!=backend["image"]',OBSERVE)

    def test_media_diagnostic_is_exact_new_generation_not_historical_fallback(self):
        source=media_observe_source()
        compile(source,"<media-observe>","exec")
        compile(MEDIA_PROBE,"<media-probe>","exec")
        self.assertIn(MEDIA_CUTOFF,MEDIA_PROBE)
        self.assertIn(MEDIA_CUTOFF,source)
        self.assertNotIn("2027-01-02T16:56:02Z",source)
        self.assertNotIn("2027-01-02T16:56:02Z",MEDIA_PROBE)
        self.assertIn('frontend["image"]!=receipt["candidate_image"]',source)
        self.assertIn('re.fullmatch(r"sha256:[0-9a-f]{64}",receipt["candidate_image"])',source)
        self.assertIn('old.get("candidate_backend")!=MEDIA_BACKEND',source)
        self.assertIn('current_compiled(frontend["id"])!=MEDIA_CSP',source)
        self.assertIn('receipt.get("new_manifest_sha256")!=MEDIA_MANIFEST',source)
        self.assertIn('receipt.get("new_sw_sha256")!=MEDIA_WORKER',source)
        self.assertIn("readonly=True",MEDIA_PROBE)
        self.assertNotIn("conn.commit()",MEDIA_PROBE)
        self.assertIn("2027-01-02T16:56:02Z",PROBE)
