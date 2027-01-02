"""Transfer one bounded encrypted result, then health-only service."""
import hashlib
import http.server
import json
import os
from pathlib import Path
import re
import stat
import urllib.request
import urllib.error

LIMIT=128*1024*1024
def main():
    os.umask(0o077)
    folder=Path.cwd()/".efhc-official-encrypted"
    cipher=folder/"artifact.cms";meta_path=folder/"ciphertext.json"
    if folder.is_symlink() or any(not stat.S_ISREG(p.lstat().st_mode) for p in (cipher,meta_path)) or meta_path.stat().st_size>256:raise ValueError()
    meta=json.loads(meta_path.read_bytes())
    if set(meta)!={"sha256","size"} or not isinstance(meta["sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",meta["sha256"]) or type(meta["size"]) is not int or not 0<meta["size"]<=LIMIT or cipher.stat().st_size!=meta["size"]:raise ValueError()
    with cipher.open("rb") as source:
        if hashlib.file_digest(source,"sha256").hexdigest()!=meta["sha256"]:raise ValueError()
    receipt_path=folder/"transferred.json"
    if receipt_path.is_symlink():raise ValueError()
    if receipt_path.exists():
        if json.loads(receipt_path.read_bytes())!=meta:raise ValueError()
        print("EFHC_BUILD_TRANSFER_ALREADY_CONFIRMED",meta["sha256"],meta["size"],flush=True)
        return
    token=os.environ["EFHC_BUILD_TRANSFER_TOKEN"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}",token):raise ValueError()
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*_args,**_kw):return None
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    request=urllib.request.Request("https://efhc-release-bridge.onrender.com/artifact-receive",
         data=cipher.read_bytes(),headers={"Authorization":"Bearer "+token,"Content-Type":"application/octet-stream",
             "Content-Length":str(meta["size"]),"X-EFHC-Artifact-SHA256":meta["sha256"]},method="POST")
    with opener.open(request,timeout=180) as response:
        data=response.read(1025)
        if response.status!=201 or len(data)>1024 or json.loads(data)!={"status":"RECEIVED",**meta}:raise ValueError()
    with receipt_path.open("x") as stream:json.dump(meta,stream)
    print("EFHC_BUILD_TRANSFER_PASS",meta["sha256"],meta["size"],flush=True)
try:main()
except Exception:print("EFHC_BUILD_TRANSFER_UNKNOWN_NO_RETRY",flush=True)
def health_status(path):
    return 200 if path in {"/health", "/healthz"} else 404

class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(health_status(self.path));self.end_headers()
    def log_message(self,*args):pass
with http.server.HTTPServer(("0.0.0.0",int(os.environ["PORT"])),Health) as server:
    server.serve_forever()
