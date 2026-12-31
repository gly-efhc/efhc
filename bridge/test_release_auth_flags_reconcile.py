"""Only the non-runtime Compose extension pathname may be normalized."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from bridge import release_auth_flags_reconcile as fix

class AuthFlagsReconcileTests(unittest.TestCase):
    def compare(self, old_extension, new_extension, extra=False):
        with tempfile.TemporaryDirectory() as d:
            old,new=Path(d)/"old.json",Path(d)/"new.json"
            a={"x-runtime":{"env_file":old_extension,"unchanged":True},"services":{n:{"environment":{"K":"v"}} for n in ("backend","scheduler","migrate","db")}}
            b=json.loads(json.dumps(a))
            b["x-runtime"]["env_file"]=new_extension
            for n in ("backend","scheduler","migrate"):
                b["services"][n]["environment"]["AUTH_PROVIDER_FLAGS"]='{"telegram":true,"ton":true}'
            if extra:b["services"]["db"]["environment"]["K"]="bad"
            old.write_text(json.dumps(a));new.write_text(json.dumps(b))
            return subprocess.run([sys.executable,"-I","-B","-c",fix.POLICY,"compare",str(old),str(new),"/old.env","/next.env"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
    def test_exact_extension_string(self):
        result=self.compare("/old.env","/next.env")
        self.assertEqual((result.returncode,result.stdout.strip()),(0,"COMPOSE_EXTENSION_PATH_NORMALIZED"))
    def test_exact_extension_structured(self):
        result=self.compare([{"path":"/old.env","required":True}],[{"path":"/next.env","required":True}])
        self.assertEqual(result.returncode,0)
    def test_reject_unknown_path_or_extra_runtime_changes(self):
        self.assertNotEqual(self.compare("/other.env","/next.env").returncode,0)
        self.assertNotEqual(self.compare("/old.env","/next.env",True).returncode,0)
    def test_guard_before_write(self):
        self.assertIn('prior no-write result required',fix.START)
        self.assertIn('auth-flags-repair-2',fix.START)
        self.assertLess(fix.SHELL.index('COMPOSE_EXTENSION_PATH_NORMALIZED'),fix.SHELL.index('mv -T -- "$scratch/next.env"'))
        subprocess.run(["bash","-n"],input=fix.SHELL.encode(),check=True)

if __name__=="__main__":unittest.main()
