"""Targeted checks for one-shot auth maintenance, no live system access."""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bridge import release_auth_flags as fix

class AuthFlagsRepairTests(unittest.TestCase):
    def test_stage_preserves_all_other_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            a,b=Path(folder)/"in",Path(folder)/"out"
            old=b"BEFORE='fixture'\r\n# AUTH_PROVIDER_FLAGS={}  # code default; preserve confirmed profile bindings\r\nAFTER=constant\n"
            a.write_bytes(old);a.chmod(0o600)
            # Adapt only fixture ownership for a non-root local test.
            policy=fix.POLICY.replace("s.st_uid!=0","s.st_uid!=os.getuid()")
            subprocess.run([sys.executable,"-c",policy,"stage",str(a),str(b)],check=True)
            self.assertEqual(a.read_bytes(),old)
            self.assertEqual(b.read_bytes(),old.replace(b"# AUTH_PROVIDER_FLAGS={}  # code default; preserve confirmed profile bindings",b"AUTH_PROVIDER_FLAGS='{\"telegram\":true,\"ton\":true}'"))
            self.assertEqual(b.stat().st_mode&0o777,0o600)
    def test_compare_rejects_unrelated_change(self):
        with tempfile.TemporaryDirectory() as folder:
            a,b=Path(folder)/"a",Path(folder)/"b"
            document={"services":{n:{"environment":{"FIXTURE":"same"}} for n in ("backend","scheduler","migrate","db")}}
            a.write_text(json.dumps(document))
            for n in ("backend","scheduler","migrate"):
                document["services"][n]["environment"]["AUTH_PROVIDER_FLAGS"]='{"telegram":true,"ton":true}'
            b.write_text(json.dumps(document))
            command=[sys.executable,"-c",fix.POLICY,"compare",str(a),str(b)]
            subprocess.run(command,check=True)
            document["services"]["db"]["environment"]["FIXTURE"]="different"
            b.write_text(json.dumps(document))
            self.assertNotEqual(subprocess.run(command,stderr=subprocess.DEVNULL).returncode,0)
    def test_false_success_rejected(self):
        with self.assertRaises(ValueError): fix.read_result('{"status":"SUCCEEDED"}')
        self.assertEqual(fix.read_result('{"status":"PENDING"}')["status"],"PENDING")
    def test_fixed_shell_and_python_compile(self):
        for code in (fix.POLICY,fix.PROBE,fix.START,fix.STATUS,fix.WORK):
            ast.parse(code)
        subprocess.run(["bash","-n"],input=fix.SHELL.encode(),check=True)
        self.assertIn("--no-deps --force-recreate --no-build",fix.SHELL)
        self.assertNotIn("down --volumes",fix.SHELL)

if __name__=="__main__":unittest.main()
