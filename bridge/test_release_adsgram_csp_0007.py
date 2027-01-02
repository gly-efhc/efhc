"""Synthetic scope and exact CSP image overlay contract (no Docker/SSH)."""
import base64
import hashlib
import json
import re
import unittest
from unittest.mock import patch

from bridge import release_adsgram_csp_0007 as csp

class AdsgramCspTest(unittest.TestCase):
    def namespace(self):
        # Only function definitions are extracted from the remote code.
        import ast
        tree=ast.parse(csp.REMOTE)
        nodes=[node for node in tree.body if isinstance(node,ast.FunctionDef)]
        namespace={"hashlib":hashlib,"json":json,"base64":base64,"re":re,
            "CSP_BEFORE":csp.CSP_BEFORE,"CSP_AFTER":csp.CSP_AFTER}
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


    def test_compiled_manifest_changes_one_exact_header_only(self):
        n=self.namespace()
        original={"headers":[{"source":"/:path*","headers":[
            {"key":"Content-Security-Policy","value":csp.CSP_BEFORE},
            {"key":"X-Content-Type-Options","value":"nosniff"}]}],"redirects":[]}
        raw=json.dumps(original,indent=2).encode()
        patched=n["patch_manifest"](raw)
        self.assertEqual(patched,raw.replace(csp.CSP_BEFORE.encode(),csp.CSP_AFTER.encode()))
        new=json.loads(patched)
        self.assertEqual(new["headers"][0]["headers"][1],original["headers"][0]["headers"][1])
        for bad in (
            dict(original,headers=[]),
            dict(original,headers=original["headers"]+original["headers"]),
            dict(original,unrelated=csp.CSP_BEFORE),
        ):
            with self.assertRaises(ValueError):
                n["patch_manifest"](json.dumps(bad).encode())

    def test_immutable_derived_image_two_file_recipe_and_modes(self):
        n=self.namespace()
        data=[{"uid":1000,"gid":1000,"mode":0o644,"data":base64.b64encode(x).decode()} for x in (b"config",b"manifest")]
        files=n["decode_files"](json.dumps(data).encode())
        recipe=n["image_overlay_dockerfile"]("efhc-frontend:adsgram-pre-"+"a"*12,files).decode().splitlines()
        self.assertEqual(recipe,[
            "FROM efhc-frontend:adsgram-pre-"+"a"*12,
            "COPY --chown=1000:1000 --chmod=0644 next.config.js /app/frontend/next.config.js",
            "COPY --chown=1000:1000 --chmod=0644 routes-manifest.json /app/frontend/.next/routes-manifest.json",
        ])
        with self.assertRaises(ValueError):
            n["image_overlay_dockerfile"]("external.example/node",files)
        with self.assertRaises(ValueError):
            n["decode_files"](json.dumps([dict(data[0],mode=0o777),data[1]]).encode())
        self.assertIn('old_image=APPROVED_OLD_IMAGE',csp.REMOTE)
        self.assertIn('len(new_layers)!=len(old_layers)+2',csp.REMOTE)
        self.assertIn('image_config(built)!=image_config(old_image)',csp.REMOTE)
        self.assertNotIn('docker("build"',csp.REMOTE)
        self.assertIn('resume-only controller requires exact interrupted receipt',csp.REMOTE)
        self.assertIn('legacy=True)!="REQUIRED_ENV_FILE_MISSING"',csp.REMOTE)
        self.assertIn('legacy=False)!="OK"',csp.REMOTE)

    def test_release_launcher_required_compose_environment(self):
        n=self.namespace()
        n["COMMAND_ENV"]={"PATH":"/usr/bin"}
        n["C"]={"source_sha":"a"*40,"version":"1.0.2"}
        old=n["compose_environment"]("/opt/efhc/shared/release.env","efhc",legacy=True)
        new=n["compose_environment"]("/opt/efhc/shared/release.env","efhc")
        self.assertEqual(new,dict(old,EFHC_ENV_FILE="/opt/efhc/shared/release.env",COMPOSE_PROJECT_NAME="efhc"))
        self.assertEqual(n["classify_compose_error"](1,b"required variable EFHC_ENV_FILE is missing"),"REQUIRED_ENV_FILE_MISSING")
        self.assertEqual(n["classify_compose_error"](1,b"unclassified diagnostic"),"OTHER_CONFIG_ERROR")
        self.assertEqual(n["classify_compose_error"](0,b""),"OK")
