"""Synthetic one-shot exact release frontend qualification controller."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

TOOLS=Path(__file__).with_name("tools")

PRODUCER_FIXTURE=b'const manifest={schema:"EFHC_PWA_BUILD_FIXTURE_SCHEMA",build_id:buildId};'

def node_version(major,minor,patch):
    return "v"+ ".".join(str(part) for part in (major,minor,patch))

class OfficialFrontendQualificationTest(unittest.TestCase):
    def namespace(self):
        original=(TOOLS/"official_builder_0006.py").read_text()
        override=(TOOLS/"official_frontend_prequalification_0007.py").read_text()
        namespace={}
        exec(compile(original.rsplit("try:main()",1)[0]+"\n"+override,
                     "<qualification-fixture>","exec"),namespace)
        compile((TOOLS/"official_frontend_prequalification_health_0007.py").read_text(),
                "<health-fixture>","exec")
        return namespace

    def fixture(self,root,namespace):
        (root/"VERSION").write_text("1.0.2\n")
        for directory in ("backend","scripts/release","frontend/public","frontend/pwa"):
            (root/directory).mkdir(parents=True)
        (root/"backend/EFHC_PACKAGE_SERIES").write_text("0007\n")
        (root/"scripts/release/series_predecessor.json").write_text(json.dumps(
            namespace["release_predecessor"]("1.0.2","0007")))
        (root/"frontend/pwa/build-release-pwa.mjs").write_bytes(PRODUCER_FIXTURE)
        namespace["capture"]=lambda args: PRODUCER_FIXTURE if args==["git","show","HEAD:frontend/pwa/build-release-pwa.mjs"] else self.fail("unexpected producer lookup")

    def test_exact_steps_clean_environment_and_receipt(self):
        namespace=self.namespace()
        with tempfile.TemporaryDirectory() as path:
            home=Path(path);root=home/"source";root.mkdir();self.fixture(root,namespace)
            source="a"*40;tree="b"*40;steps=[]
            def fake(label,args,frontend,environment,**_kw):
                self.assertEqual(frontend,root/"frontend")
                self.assertNotIn("EFHC_BUILD_TRANSFER_TOKEN",environment)
                self.assertNotIn("PRIVATE_SECRET",environment)
                self.assertEqual(environment["NEXT_PUBLIC_API_PROXY_TARGET"],"http://backend:8000")
                steps.append(label)
                if label=="NODE24":return node_version(24,14,0)
                if label=="NPM":return "11.9.0"
                if label=="PWA":
                    (frontend/"public/pwa-build.json").write_text(json.dumps(
                        {"schema":"EFHC_PWA_BUILD_FIXTURE_SCHEMA","source_commit":source,
                         "next_build_id":source,"generated_from":"actual_next_server_static_build",
                         "static_export":False,"build_id":"c"*24,"public_routes":["/"]}))
            namespace["qualification_step"]=fake
            with patch.dict(os.environ,{"PRIVATE_SECRET":"synthetic","EFHC_BUILD_TRANSFER_TOKEN":"synthetic"}),\
                 patch("shutil.which",side_effect=lambda name:"/fixture/"+name):
                namespace["package_from_pristine"](root,home/"unbuilt",source,tree,
                    "1.0.2","0007",{},b"",{})
            self.assertEqual(steps,["NODE24","NPM","INSTALL","BUILD","PWA","WALLET"])
            result=json.loads((home/namespace["QUALIFY_RECEIPT"]).read_bytes())
            self.assertEqual(result["source_sha"],source)
            self.assertEqual(result["source_tree"],tree)
            self.assertEqual(result["wallet"],"PASS")
            self.assertFalse((home/"unbuilt").exists())

    def test_wrong_node_stops_before_install_and_receipt(self):
        namespace=self.namespace()
        with tempfile.TemporaryDirectory() as path:
            home=Path(path);root=home/"source";root.mkdir();self.fixture(root,namespace)
            steps=[]
            def fake(label,*_args,**_kw):
                steps.append(label)
                return node_version(23,11,0)
            namespace["qualification_step"]=fake
            with patch("shutil.which",side_effect=lambda name:"/fixture/"+name):
                with self.assertRaises(ValueError):
                    namespace["package_from_pristine"](root,home/"unbuilt","a"*40,
                        "b"*40,"1.0.2","0007",{},b"",{})
            self.assertEqual(steps,["NODE24"])
            self.assertFalse((home/namespace["QUALIFY_RECEIPT"]).exists())


    def test_producer_schema_rejects_nonmatching_or_ambiguous_source(self):
        namespace=self.namespace()
        with tempfile.TemporaryDirectory() as path:
            root=Path(path);self.fixture(root,namespace)
            self.assertEqual(namespace["producer_schema"](root),"EFHC_PWA_BUILD_FIXTURE_SCHEMA")
            producer=root/"frontend/pwa/build-release-pwa.mjs"
            producer.write_bytes(PRODUCER_FIXTURE+b"\n// tampered")
            with self.assertRaises(ValueError):
                namespace["producer_schema"](root)
            raw=PRODUCER_FIXTURE+b"\n"+PRODUCER_FIXTURE
            producer.write_bytes(raw);namespace["capture"]=lambda args:raw
            with self.assertRaises(ValueError):
                namespace["producer_schema"](root)
