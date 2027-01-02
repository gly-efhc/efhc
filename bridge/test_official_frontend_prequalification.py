"""Synthetic one-shot exact release frontend qualification controller."""
import hashlib
import io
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

    def pinned_fixture(self,namespace):
        namespace["install_pinned_node"]=lambda home: (home/"bin/node",home/"lib/npm-cli.js","d"*64)

    def test_exact_steps_clean_environment_and_receipt(self):
        namespace=self.namespace()
        with tempfile.TemporaryDirectory() as path:
            home=Path(path);root=home/"source";root.mkdir();self.fixture(root,namespace)
            source="a"*40;tree="b"*40;steps=[]
            self.pinned_fixture(namespace)
            def fake(label,args,frontend,environment,**_kw):
                self.assertEqual(frontend,root/"frontend")
                self.assertNotIn("EFHC_BUILD_TRANSFER_TOKEN",environment)
                self.assertNotIn("PRIVATE_SECRET",environment)
                self.assertEqual(environment["NEXT_PUBLIC_API_PROXY_TARGET"],"http://backend:8000")
                steps.append(label)
                if label=="NODE24":return node_version(*namespace["NODE_RELEASE"])
                if label=="NPM":return ".".join(map(str,namespace["NODE_NPM_RELEASE"]))
                if label=="PWA":
                    (frontend/"public/pwa-build.json").write_text(json.dumps(
                        {"schema":"EFHC_PWA_BUILD_FIXTURE_SCHEMA","source_commit":source,
                         "next_build_id":source,"generated_from":"actual_next_server_static_build",
                         "static_export":False,"build_id":"c"*24,"public_routes":["/"]}))
            namespace["qualification_step"]=fake
            with patch.dict(os.environ,{"PRIVATE_SECRET":"synthetic","EFHC_BUILD_TRANSFER_TOKEN":"synthetic"}):
                namespace["package_from_pristine"](root,home/"unbuilt",source,tree,
                    "1.0.2","0007",{},b"",{})
            self.assertEqual(steps,["NODE24","NPM","INSTALL","BUILD","PWA","WALLET"])
            result=json.loads((home/namespace["QUALIFY_RECEIPT"]).read_bytes())
            self.assertEqual(result["source_sha"],source)
            self.assertEqual(result["source_tree"],tree)
            self.assertEqual(result["wallet"],"PASS")
            self.assertEqual(result["node_archive_sha256"],"d"*64)
            self.assertFalse((home/"unbuilt").exists())

    def test_wrong_node_stops_before_install_and_receipt(self):
        namespace=self.namespace()
        with tempfile.TemporaryDirectory() as path:
            home=Path(path);root=home/"source";root.mkdir();self.fixture(root,namespace)
            steps=[]
            self.pinned_fixture(namespace)
            def fake(label,*_args,**_kw):
                steps.append(label)
                return node_version(23,11,0)
            namespace["qualification_step"]=fake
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


    def test_node_distribution_hash_mismatch_never_extracts(self):
        namespace=self.namespace()
        class FixtureResponse(io.BytesIO):
            status=200
        class FixtureOpener:
            def open(self,url,timeout):
                version=node_version(*namespace["NODE_RELEASE"])
                self_url="https://nodejs.org/dist/"+version+"/node-"+version+"-linux-x64.tar.xz"
                self.test.assertEqual(url,self_url)
                return FixtureResponse(b"synthetic incorrect distribution")
        fake=FixtureOpener();fake.test=self
        with tempfile.TemporaryDirectory() as path,\
             patch("platform.system",return_value="Linux"),\
             patch("platform.machine",return_value="x86_64"),\
             patch("urllib.request.build_opener",return_value=fake),\
             patch("tarfile.open") as extract:
            home=Path(path)
            with self.assertRaises(ValueError):
                namespace["install_pinned_node"](home)
            extract.assert_not_called()
            archive=home/"node-distribution.tar.xz"
            namespace["verify_node_archive"](archive,hashlib.sha256(archive.read_bytes()).hexdigest())
            with self.assertRaises(ValueError):
                namespace["verify_node_archive"](archive,"f"*64)
