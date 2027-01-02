"""Synthetic scope and exact CSP image overlay contract (no Docker/SSH)."""
import hashlib
import json
import unittest
from unittest.mock import patch

from bridge import release_adsgram_csp_0007 as csp

class AdsgramCspTest(unittest.TestCase):
    def namespace(self):
        # Only function definitions are extracted from the remote code.
        import ast
        tree=ast.parse(csp.REMOTE)
        nodes=[node for node in tree.body if isinstance(node,ast.FunctionDef)]
        namespace={"hashlib":hashlib}
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"<csp-fixture>","exec"),namespace)
        return namespace

    def test_actual_policy_single_origin_only(self):
        prior={part.split()[0]:part.split()[1:] for part in csp.CSP_BEFORE.split("; ")}
        after={part.split()[0]:part.split()[1:] for part in csp.CSP_AFTER.split("; ")}
        self.assertEqual(set(prior),set(after))
        self.assertEqual(after.pop("script-src"),prior.pop("script-src")+["https://sad.adsgram.ai"])
        self.assertEqual(prior,after)

    def test_exact_source_projection(self):
        n=self.namespace()
        old=b'fixture "https://telegram.org", tail'
        new=b'fixture "https://telegram.org https://sad.adsgram.ai", tail'
        n.update(BEFORE_SHA=hashlib.sha256(old).hexdigest(),AFTER_SHA=hashlib.sha256(new).hexdigest())
        self.assertEqual(n["patch_config"](old),new)
        with self.assertRaises(ValueError):n["patch_config"](old+old)
        n["AFTER_SHA"]="0"*64
        with self.assertRaises(ValueError):n["patch_config"](old)

    def test_https_head_exact_single_policy(self):
        n=self.namespace()
        raw=b"HTTP/2 200\r\ncontent-security-policy: "+csp.CSP_AFTER.encode()+b"\r\n\r\n"
        self.assertEqual(n["csp_from_headers"](raw),csp.CSP_AFTER)
        for bad in (raw+raw,raw.replace(b"200",b"403",1),b"HTTP/2 200\r\n\r\n"):
            with self.assertRaises(ValueError):n["csp_from_headers"](bad)

    def test_exact_test_proof_and_no_write_without_approval(self):
        proof={"public_sha":csp.PUBLIC_SHA,"pages_build_sha":csp.PUBLIC_SHA,
            "native_pass":True,"test_publication_verified":True}
        csp.authorized_test(json.dumps(proof))
        with self.assertRaises(ValueError):csp.authorized_test(json.dumps(dict(proof,test_publication_verified=False)))
        with self.assertRaises(ValueError):csp.authorized_test(json.dumps(dict(proof,pages_build_sha="f"*40)))
        with patch.object(csp.series,"configured_candidate",return_value=({},{})), \
                patch.object(csp.prior,"transport_for") as transport:
            csp.start(object(),"{}",approval="wrong",test_proof=json.dumps(proof),apply=True)
            transport.assert_not_called()
        compile(csp.REMOTE,"<remote>","exec")
