"""Synthetic dirty/shallow clone qualification of the official build controller."""
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

CONTROLLER=Path(__file__).with_name("tools")/"official_builder_0006.py"

def git(root,*args):
    return subprocess.check_output(
        ["git","-C",str(root),*args],stderr=subprocess.DEVNULL,
    ).decode().strip()

def sha(data):
    return hashlib.sha256(data).hexdigest()

class PristineBuilderTest(unittest.TestCase):
    def test_dirty_shallow_clone_uses_only_exact_pristine_worktree(self):
        for series in ("0006","0007"):
            with self.subTest(series=series):
                self._run_pristine_fixture(series)

    def _run_pristine_fixture(self,series):
        raw=CONTROLLER.read_text()
        namespace={}
        exec(compile(raw.rsplit("try:main()",1)[0],"<fixture>","exec"),namespace)
        previous=Path.cwd()
        try:
            with tempfile.TemporaryDirectory(prefix="efhc-builder-fixture-") as temp:
                parent_dir=Path(temp)
                repo=parent_dir/"repo";repo.mkdir()
                git(repo,"init","-q")
                git(repo,"config","user.email","fixture@example.invalid")
                git(repo,"config","user.name","Fixture")
                (repo/"README").write_text("prior")
                git(repo,"add",".");git(repo,"commit","-qm","parent")
                base=git(repo,"rev-parse","HEAD")
                patch_data=json.dumps({"base":base,"changes":[],"target_release_version":"1.0.2"},separators=(",",":")).encode()
                source_lock={"public_repo":"gly-efhc/efhc","backend_projection_repo":"EFHC-Project/EFHC_cod",
                    "backend_parity":"EXACT_EXCEPT_DECLARED_RELEASE_PROJECTION","backend_runtime_app_mismatch_count":0,
                    "backend_render_live_sha":"b"*40,"backend_projection_sha":"b"*40,"backend_verified_blob_count":2,
                    "backend_source_blob_count":2,"release_projection":{},"public_sha":"a"*40,
                    "provenance":{"release_semver_transition":{"base_commit":base,"patch_sha256":sha(patch_data),
                    "release_version":"1.0.2","official_series":series}}}
                predecessor=namespace["release_predecessor"]("1.0.2",series)
                if series=="0007":
                    source_lock["provenance"]["prior_signed_source"]={
                        "version":"1.0.2","series":"0006",
                        "release_sha":"9f22b22bbb2627f68b0b39e7b2bda2c2db53be2a",
                        "release_tree":"66979638962e9186e15cd6cf569d6fa6a627337e",
                        "signed_inner_zip_sha256":"2ffe76b511655701a4541c728f743616a4fd34842290115a2c2ef34b61885244",
                        "signed_outer_manifest_sha256":"8c25f988aec4d48067cce5d3efaf51d604c7bd1da82aa779ce98407f19c0745a",
                        "signed_run_sha256":"83ba5453fef15a7ba218ec9b8b80767c1a4ff6a1b3145a83257e3eb9965dcd3c",
                        "signer_fingerprint":"E736775540D72A4F455D1E57C19722803B9A1687",
                    }
                namespace["verify_prior_signed_source"](source_lock,"1.0.2",series)
                if series=="0007":
                    prior=source_lock["provenance"]["prior_signed_source"]
                    for key in tuple(prior):
                        bad=dict(source_lock,provenance=dict(source_lock["provenance"],
                                 prior_signed_source=dict(prior,**{key:"rejected"})))
                        with self.assertRaises(ValueError):
                            namespace["verify_prior_signed_source"](bad,"1.0.2",series)
                lock=json.dumps(source_lock,separators=(",",":")).encode()+b"\n"
                trusted={"VERSION":b"1.0.2\n","backend/EFHC_PACKAGE_SERIES":(series+"\n").encode(),
                    "scripts/release/series_predecessor.json":json.dumps(predecessor).encode(),
                    "RELEASE_SOURCE.json":lock,".env.example":b"SYNTHETIC=example\n",
                    "scripts/release/release_package.py":b"fixture release package\n",
                    "scripts/release/sfx_manifest.py":b"fixture manifest\n",
                    "scripts/release/sfx_verify.py":b"fixture verifier\n"}
                for relative,data in trusted.items():
                    path=repo/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
                git(repo,"add",".");git(repo,"commit","-qm","exact child")
                source=git(repo,"rev-parse","HEAD");tree=git(repo,"rev-parse","HEAD^{tree}")
                original=parent_dir/"render";git(parent_dir,"clone","-q","--depth","1",repo.as_uri(),str(original))
                git(original,"remote","set-url","origin","https://synthetic:synthetic@github.com/EFHC-Project/EFHC.git")
                self.assertEqual(git(original,"rev-parse","--is-shallow-repository"),"true")
                self.assertNotEqual(subprocess.run(["git","-C",str(original),"rev-parse","HEAD^"],
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode,0)
                (original/"generated.tmp").write_bytes(b"Render generated sentinel")
                (original/"VERSION").write_bytes(b"dirty local version")
                dirty_before=git(original,"status","--porcelain","--untracked-files=all")
                worktree_dirs=[]
                def only_verified_checkout(root,output,selected,selected_tree,*_args):
                    self.assertNotEqual(root,original)
                    self.assertEqual(Path.cwd(),root)
                    self.assertEqual(git(root,"rev-parse","HEAD"),source)
                    self.assertEqual(git(root,"rev-parse","HEAD^{tree}"),tree)
                    self.assertEqual(git(root,"status","--porcelain","--untracked-files=all"),"")
                    self.assertEqual(selected,source);self.assertEqual(selected_tree,tree)
                    self.assertEqual(output,original/".efhc-official-encrypted")
                    self.assertFalse((root/"generated.tmp").exists())
                    for relative,data in trusted.items():
                        self.assertEqual((root/relative).read_bytes(),data)
                    worktree_dirs.append(root)
                    output.mkdir(mode=0o700);(output/"fixture").write_bytes(b"synthetic only")
                namespace["package_from_pristine"]=only_verified_checkout
                env={"EFHC_BUILD_EXPECTED_SHA":source,"EFHC_BUILD_EXPECTED_TREE":tree,
                    "EFHC_BUILD_RELEASE_VERSION":"1.0.2","EFHC_BUILD_SERIES":series,
                    "EFHC_BUILD_PATCH_SPEC":patch_data.decode(),"EFHC_BUILD_PATCH_SHA256":sha(patch_data),
                    "EFHC_BUILD_SOURCE_LOCK_SHA256":sha(lock),
                    "EFHC_BUILD_EXPECTED_REPO":"https://github.com/EFHC-Project/EFHC"}
                os.chdir(original)
                with patch.dict(os.environ,dict(env,EFHC_BUILD_SERIES="0008")):
                    with self.assertRaises((ValueError,KeyError)):
                        namespace["main"]()
                with patch.dict(os.environ,env):
                    namespace["main"]()
                self.assertEqual(len(worktree_dirs),1)
                self.assertFalse(worktree_dirs[0].exists())
                self.assertEqual(git(original,"rev-parse","HEAD"),source)
                self.assertEqual((original/"VERSION").read_bytes(),b"dirty local version")
                self.assertEqual((original/"generated.tmp").read_bytes(),b"Render generated sentinel")
                self.assertEqual((original/".efhc-official-encrypted/fixture").read_bytes(),b"synthetic only")
                self.assertIn(dirty_before.splitlines()[0],git(original,"status","--porcelain","--untracked-files=all"))
                self.assertEqual(len([x for x in git(original,"worktree","list","--porcelain").splitlines() if x.startswith("worktree ")]),1)
                self.assertTrue(namespace["canonical_origin"]("https://synthetic:synthetic@github.com/EFHC-Project/EFHC.git"))
                self.assertFalse(namespace["canonical_origin"]("https://github.com.evil.invalid/EFHC-Project/EFHC"))
                proof=namespace["origin_proof"]
                configured="https://github.com/EFHC-Project/EFHC"
                self.assertTrue(proof(configured,namespace["origin_metadata"]())[0])
                git(original,"remote","remove","origin")
                self.assertEqual(namespace["origin_metadata"](),[])
                self.assertTrue(proof(configured,namespace["origin_metadata"]())[0])
                git(original,"remote","add","origin","file:///opt/render/cache/fixture")
                mirrored=proof(configured,namespace["origin_metadata"]())
                self.assertTrue(mirrored[0]);self.assertTrue(mirrored[1]["mirror_metadata_present"])
                git(original,"remote","set-url","origin","https://github.com/other/repository")
                contradicted=proof(configured,namespace["origin_metadata"]())
                self.assertFalse(contradicted[0]);self.assertTrue(contradicted[1]["direct_repo_conflict"])
                self.assertFalse(proof(configured,["https://gitlab.com/other/repository"])[0])
                self.assertFalse(proof(configured,["https://github.com.evil.invalid/EFHC-Project/EFHC"])[0])
                self.assertFalse(proof("https://github.com/other/repository",[])[0])

        finally:
            os.chdir(previous)

    def test_health_route_supports_render_config_and_existing_alias(self):
        transfer=CONTROLLER.with_name("official_builder_transfer_0006.py")
        module=ast.parse(transfer.read_text())
        function=next(node for node in module.body
                      if isinstance(node,ast.FunctionDef) and node.name=="health_status")
        namespace={}
        exec(compile(ast.Module(body=[function],type_ignores=[]),"<fixture>","exec"),namespace)
        health=namespace["health_status"]
        self.assertEqual(health("/health"),200)
        self.assertEqual(health("/healthz"),200)
        self.assertEqual(health("/artifact-receive"),404)
