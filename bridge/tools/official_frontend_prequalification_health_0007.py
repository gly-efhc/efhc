"""Health-only service for exact RELEASE frontend qualification, no transfer."""
import http.server
import json
import os
from pathlib import Path
import re
import stat

receipt=Path.cwd()/".efhc-release-qualification.json"
if not stat.S_ISREG(receipt.lstat().st_mode) or not 0<receipt.stat().st_size<=2048:
    raise SystemExit("RELEASE_FRONTEND_RECEIPT_UNAVAILABLE")
result=json.loads(receipt.read_bytes())
if (result.get("status")!="RELEASE_FRONTEND_QUALIFIED"
        or result.get("source_sha")!=os.environ["EFHC_BUILD_EXPECTED_SHA"]
        or result.get("source_tree")!=os.environ["EFHC_BUILD_EXPECTED_TREE"]
        or result.get("version")!=os.environ["EFHC_BUILD_RELEASE_VERSION"]
        or result.get("series")!=os.environ["EFHC_BUILD_SERIES"]
        or any(result.get(k)!="PASS" for k in ("build","pwa","wallet"))
        or not re.fullmatch(r"[0-9a-f]{24}",result.get("pwa_build",""))):
    raise SystemExit("RELEASE_FRONTEND_RECEIPT_MISMATCH")
print("EFHC_RELEASE_FRONTEND_RECEIPT_READY",result["source_sha"],result["pwa_build"],flush=True)
class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path in {"/health","/healthz"} else 404)
        self.end_headers()
    def log_message(self,*args):pass
with http.server.HTTPServer(("0.0.0.0",int(os.environ["PORT"])),Health) as server:
    server.serve_forever()
