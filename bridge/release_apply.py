"""One explicitly approved first RELEASE apply; delegates to native Worker."""
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time

from .release_setup_bootstrap import (
    ROOT, SIGNED, SIGNED_SHA, SFX_SHA, SOURCE, FINGERPRINT, KEYRING_SHA,
    SIGNATURE_SHA, VERIFIER_BLOB, META, Bootstrap, renewal_command,
)

OPERATION = "080c9e4ddd85fec0d24cb0a2a9f9874b"
VERSION = "1.0.0"
DOMAIN = "efhc.link"
API = "api.efhc.link"
IP = "2.26.172.124"
REQUEST = {
    "operation_id": OPERATION, "target_id": META["target_id"],
    "action": "install", "release_sha": SOURCE, "artifact_sha256": SFX_SHA,
}
STATUS = {"command": "status", "operation_id": OPERATION,
          "target_id": META["target_id"]}

COMMON = r"""
import hashlib, json, os, re, stat, subprocess, sys
from pathlib import Path
root = Path(ROOT)
bundle = root / "bundle"
release = Path("/opt/efhc")
state = root / "apply-worker-state"
inbox = root / "apply-worker-inbox"
worker = root / "apply-worker.py"
post = root / "apply-postverify.py"
marker = root / "apply-worker-ready"
config = root / "apply-worker.json"
env_file = root / "work/input/release.env"
COMMAND_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C.UTF-8",
               "LANG": "C.UTF-8", "HOME": "/root"}
def safe(path, directory=False):
    st = path.lstat()
    if (path.resolve() != path or st.st_uid != 0 or st.st_mode & 0o077
            or not (stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode))):
        raise ValueError("unsafe path")
def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()
def read_metadata(path):
    safe(path)
    if path.stat().st_size > 8192:
        raise ValueError("metadata bound")
    return json.loads(path.read_bytes())
def pure(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
def put(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT |
                           os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as output:
        output.write(data)
        output.flush()
        os.fsync(output.fileno())
def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
def fixed_worker(command):
    safe(worker)
    safe(config)
    result = subprocess.run(["/usr/bin/python3", "-I", "-B", str(worker)],
                            input=pure(command), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, check=True,
                            timeout=45, env=COMMAND_ENV, close_fds=True)
    if not 0 < len(result.stdout) <= 4096:
        raise ValueError("bad worker result")
    response = json.loads(result.stdout)
    if response.get("operation_id") != OPERATION or response.get("target_id") != META["target_id"]:
        raise ValueError("bad identity")
    return response
"""

INIT_APPLY = COMMON + r"""
import shutil, socket
safe(root, True)
safe(root / "stage-ready")
safe(root / "state/claim", True)
claim = read_metadata(root / "state/claim/state.json")
if claim != {**META, "operation_id": OPERATION, "status": "PREPARED"}:
    raise ValueError("prepared claim required")
safe(root / "owner-session.redeemed")
safe(env_file)
if stat.S_IMODE(env_file.lstat().st_mode) != 0o600:
    raise ValueError("staged env permissions")
p = json.loads(sys.stdin.buffer.read(160001))
if set(p) != {"worker", "worker_sha", "post", "post_sha"}:
    raise ValueError("invalid payload")
for key in ("worker", "post"):
    if hashlib.sha256(p[key].encode()).hexdigest() != p[key + "_sha"]:
        raise ValueError("code digest mismatch")
for host in (DOMAIN, API):
    addresses = {r[4][0] for r in socket.getaddrinfo(host, 443, socket.AF_INET,
                                                    socket.SOCK_STREAM)}
    if addresses != {IP}:
        raise ValueError("DNS mismatch")
archive = Path(SIGNED)
safe(archive)
if archive.stat().st_size != 11198332 or digest(archive) != SIGNED_SHA:
    raise ValueError("signed archive mismatch")
run = bundle / "SFX_EFHC_0001.run"
sig = bundle / "SFX_EFHC_0001.run.sig"
checksum = bundle / "SFX_EFHC_0001.run.sha256"
keyring = bundle / "RELEASE-trusted.gpg"
verifier = bundle / "sfx_verify.py"
for path in (run, sig, checksum, keyring, verifier):
    safe(path)
if (run.stat().st_size != 11354505 or digest(run) != SFX_SHA
        or digest(sig) != SIGNATURE_SHA or digest(keyring) != KEYRING_SHA
        or checksum.read_bytes() != (SFX_SHA + "  SFX_EFHC_0001.run\n").encode()):
    raise ValueError("signed pins mismatch")
verify = verifier.read_bytes()
if hashlib.sha1(("blob %d\0" % len(verify)).encode() + verify).hexdigest() != VERIFIER_BLOB:
    raise ValueError("independent verifier mismatch")
wanted = {"target_id": META["target_id"], "state_dir": str(state),
          "inbox_dir": str(inbox), "release_home": str(release),
          "verifier": str(verifier), "keyring": str(keyring),
          "fingerprint": FINGERPRINT, "install_env_file": str(env_file)}
if os.path.lexists(marker):
    safe(marker)
    if (read_metadata(config) != wanted or digest(worker) != p["worker_sha"]
            or digest(post) != p["post_sha"]):
        raise ValueError("existing staged installer mismatch")
    # Never resubmit on restart. The native journal is the sole authority.
    print(json.dumps(fixed_worker(STATUS), separators=(",", ":")))
    raise SystemExit(0)
for path in (worker, post, config, state, inbox, release / "current"):
    if os.path.lexists(path):
        raise ValueError("existing or partial install stage")
state.mkdir(mode=0o700)
inbox.mkdir(mode=0o700)
delivery = inbox / SFX_SHA
delivery.mkdir(mode=0o700)
for item in (run, sig, checksum):
    destination = delivery / item.name
    with item.open("rb") as source, os.fdopen(os.open(destination,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as out:
        shutil.copyfileobj(source, out, length=65536)
        out.flush()
        os.fsync(out.fileno())
    if digest(destination) != digest(item):
        raise ValueError("copy mismatch")
put(worker, p["worker"].encode())
put(post, p["post"].encode())
put(config, pure(wanted))
put(marker, b"READY\n")
for path in (delivery, inbox, state, root):
    sync_dir(path)
# Native worker reserves a durable journal and launches its own systemd unit.
# This call returns promptly; no SSH connection holds the installer open.
print(json.dumps(fixed_worker({"command": "submit", "request": REQUEST}),
                 separators=(",", ":")))
"""

WORKER_STATUS = COMMON + r"""
print(json.dumps(fixed_worker(STATUS), separators=(",", ":")))
"""

POST_COMMON = COMMON + r"""
post_dir = root / "apply-post"
post_state = post_dir / "status.json"
def save(value):
    temp = post_dir / ".status-next"
    if os.path.lexists(temp):
        raise ValueError("partial status")
    put(temp, pure(value))
    os.replace(temp, post_state)
    sync_dir(post_dir)
def successful_worker():
    worker_status = fixed_worker(STATUS)
    return (worker_status.get("status") == "SUCCEEDED"
            and worker_status.get("observed_release_sha") == SOURCE
            and worker_status.get("observed_version") == VERSION
            and worker_status.get("health_ok") is True)
def post_status():
    if not os.path.lexists(post_dir):
        return {"status": "NOT_STARTED"}
    safe(post_dir, True)
    return read_metadata(post_state)
"""

POST_START = POST_COMMON + r"""
if os.path.lexists(post_dir):
    print(json.dumps(post_status(), separators=(",", ":")))
    raise SystemExit(0)
if not successful_worker():
    raise ValueError("successful native install required")
post_dir.mkdir(mode=0o700)
save({"status": "PENDING"})
sync_dir(root)
subprocess.run(["/usr/bin/systemd-run", "--quiet", "--no-block",
                "--unit=efhc-release-postverify-" + OPERATION,
                "--property=Type=exec", "--property=RuntimeMaxSec=400",
                "--property=StandardOutput=null", "--property=StandardError=null",
                "--property=UMask=0077", "/usr/bin/python3", "-I", "-B", str(post)],
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
               check=True, timeout=30, env=COMMAND_ENV)
print(json.dumps(post_status(), separators=(",", ":")))
"""

POST_STATUS = POST_COMMON + r"""
print(json.dumps(post_status(), separators=(",", ":")))
"""

POST_WORK = POST_COMMON + r"""
import http.client, socket, ssl, time
# This helper runs inside the backend container. It does not print/use
# credentials outside the Bot API request; only a boolean exit status.
BOT_CHECK = '''
import json, os, sys
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler
class NoRedirect(HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs): return None
try:
 token=os.environ["TELEGRAM_BOT_TOKEN"]
 opener=build_opener(ProxyHandler({}),NoRedirect())
 with opener.open("https://api.telegram.org/bot"+token+"/getMe",timeout=15) as r:
  data=json.loads(r.read(8193))
 result=data.get("result",{})
 ok=data.get("ok") is True and result.get("is_bot") is True and result.get("username","").casefold()=="efhc_bot"
 sys.exit(0 if ok else 1)
except Exception:
 sys.exit(1)
'''
def run(argv, captured=False, timeout=30):
    result = subprocess.run(argv, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE if captured else subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, check=True, timeout=timeout,
                            env=COMMAND_ENV, close_fds=True)
    if captured and len(result.stdout) > 8192:
        raise ValueError("output bound")
    return result.stdout.decode("utf-8","strict") if captured else ""
def https_ok(host,path):
    try:
        addresses={r[4][0] for r in socket.getaddrinfo(host,443,socket.AF_INET,
                                                     socket.SOCK_STREAM)}
        if addresses != {IP}:
            return False
        connection=http.client.HTTPSConnection(host,timeout=7,
                                               context=ssl.create_default_context())
        try:
            connection.request("GET",path,headers={"Host":host})
            return connection.getresponse().status == 200
        finally:
            connection.close()
    except Exception:
        return False
def container(project, service):
    output=run(["/usr/bin/docker","ps","--filter","label=com.docker.compose.project="+project,
                "--filter","label=com.docker.compose.service="+service,
                "--format","{{.ID}}"],True).splitlines()
    if len(output)!=1 or not re.fullmatch(r"[a-f0-9]{12,64}",output[0]):
        raise ValueError("container identity")
    return output[0]
if post_status() != {"status":"PENDING"} or not successful_worker():
    raise SystemExit(1)
report={"status":"RUNNING","health_ok":True,"db_local":False,"https_app":False,
        "https_api":False,"bot_identity":False,"webhook":"NOT_RUN"}
save(report)
try:
    project_path=release/"shared/compose-project"
    safe(project_path)
    if project_path.stat().st_size>128:
        raise ValueError("project metadata")
    project=project_path.read_text("ascii").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}",project):
        raise ValueError("project metadata")
    db=container(project,"db")
    info=run(["/usr/bin/docker","inspect","--format",
              "{{.State.Health.Status}}|{{.Config.Image}}",db],True).strip()
    if not info.startswith("healthy|") or "postgres" not in info.partition("|")[2].lower():
        raise ValueError("db health")
    run(["/usr/bin/docker","exec",db,"pg_isready","-q"])
    report["db_local"]=True
    backend=container(project,"backend")
    run(["/usr/bin/docker","exec",backend,"python","-c",BOT_CHECK],False,30)
    report["bot_identity"]=True
    deadline=time.monotonic()+180
    while time.monotonic()<deadline:
        report["https_app"]=https_ok(DOMAIN,"/")
        report["https_api"]=https_ok(API,"/api/health")
        save(report)
        if report["https_app"] and report["https_api"]:
            break
        time.sleep(5)
    if not report["https_app"] or not report["https_api"]:
        report["status"]="INSTALLED_TLS_PENDING"
        save(report)
        raise SystemExit(0)
    webhook=release/"current/scripts/release/set_telegram_webhook.sh"
    # The canonical script performs no-write HTTPS secret probe, refuses
    # foreign existing webhook, and confirms getWebhookInfo readback.
    output=run(["/bin/bash",str(webhook),"--if-free"],True,90)
    expected="[EFHC] Telegram confirmed https://"+API+"/api/tg/webhook."
    if expected in output.splitlines():
        report["webhook"]="CONFIRMED"
        report["status"]="SUCCEEDED"
    elif "[EFHC] Telegram уже использует другой webhook." in output:
        report["webhook"]="FOREIGN_PRESERVED"
        report["status"]="INSTALLED_WEBHOOK_FOREIGN"
    else:
        report["webhook"]="UNKNOWN"
        report["status"]="INSTALLED_WEBHOOK_UNCERTAIN"
    save(report)
except Exception:
    report["status"]="INSTALLED_POSTCHECK_UNCERTAIN"
    save(report)
"""


def fixed_command(script):
    import shlex
    pins = {name: globals()[name] for name in (
        "ROOT", "SIGNED", "SIGNED_SHA", "SFX_SHA", "SOURCE", "FINGERPRINT",
        "KEYRING_SHA", "SIGNATURE_SHA", "VERIFIER_BLOB", "META",
        "OPERATION", "VERSION", "DOMAIN", "API", "IP", "REQUEST", "STATUS")}
    text = "\n".join(f"{k}={v!r}" for k,v in pins.items()) + "\n" + script
    return "/usr/bin/python3 -I -B -c " + shlex.quote(text)


def post_source():
    pins = {name: globals()[name] for name in (
        "ROOT", "SOURCE", "META", "OPERATION", "VERSION", "DOMAIN", "API",
        "IP", "STATUS")}
    return "\n".join(f"{k}={v!r}" for k,v in pins.items()) + "\n" + POST_WORK


def transport_for(control):
    return Bootstrap(control,
        os.environ["BRIDGE_BOOTSTRAP_PUBLIC_FINGERPRINT"],
        os.environ["BRIDGE_SSH_HOST"],
        os.environ["BRIDGE_BOOTSTRAP_HOST_FINGERPRINT"])


def safe_response(raw, post=False):
    data = json.loads(raw)
    if not isinstance(data,dict):
        raise ValueError("invalid status")
    if post:
        allowed = {"status", "health_ok", "db_local", "https_app", "https_api",
                   "bot_identity", "webhook"}
        states = {"NOT_STARTED", "PENDING", "RUNNING", "SUCCEEDED",
                  "INSTALLED_TLS_PENDING", "INSTALLED_WEBHOOK_FOREIGN",
                  "INSTALLED_WEBHOOK_UNCERTAIN", "INSTALLED_POSTCHECK_UNCERTAIN"}
        if set(data)-allowed or data.get("status") not in states:
            raise ValueError("invalid status")
        for key in allowed-{"status","webhook"}:
            if key in data and type(data[key]) is not bool:
                raise ValueError("invalid status flag")
        if "webhook" in data and data["webhook"] not in {
                "NOT_RUN","CONFIRMED","FOREIGN_PRESERVED","UNKNOWN"}:
            raise ValueError("invalid webhook status")
        return data
    allowed={"operation_id","target_id","status","action","release_sha",
             "artifact_sha256","observed_release_sha","observed_version",
             "health_ok","error_code"}
    if (set(data)-allowed or data.get("operation_id")!=OPERATION
            or data.get("target_id")!=META["target_id"]
            or data.get("status") not in {"PENDING","RUNNING","SUCCEEDED",
                                          "FAILED","RECONCILE_REQUIRED","NOT_FOUND"}):
        raise ValueError("invalid worker status")
    for key,val in (("action","install"),("release_sha",SOURCE),
                    ("artifact_sha256",SFX_SHA)):
        if key in data and data[key]!=val:
            raise ValueError("worker identity mismatch")
    if data["status"]=="SUCCEEDED" and (
            data.get("observed_release_sha")!=SOURCE
            or data.get("observed_version")!=VERSION
            or data.get("health_ok") is not True):
        raise ValueError("unproven installation")
    if "error_code" in data and not re.fullmatch(r"[A-Z_]{1,64}", data["error_code"]):
        raise ValueError("invalid worker error")
    return data


def worker_source():
    source=(Path(__file__).resolve().parent / "vps_worker.py").read_text("utf-8")
    original='CONFIG_PATH = Path("/etc/efhc-bridge/worker.json")'
    if source.count(original)!=1:
        raise ValueError("worker config contract")
    return source.replace(original, 'CONFIG_PATH = Path("'+ROOT+'/apply-worker.json")')


def publish(label, data):
    print(label+" "+json.dumps(data,separators=(",",":")),flush=True)


def start(control):
    transport=transport_for(control)
    worker=worker_source()
    post=post_source()
    payload=json.dumps({"worker":worker,
                        "worker_sha":hashlib.sha256(worker.encode()).hexdigest(),
                        "post":post,"post_sha":hashlib.sha256(post.encode()).hexdigest()},
                       separators=(",",":")).encode()
    result=safe_response(transport.call(fixed_command(INIT_APPLY),payload,90))
    publish("BRIDGE_RELEASE_APPLY_STATUS",result)
    def watch():
        previous=result
        try:
            while previous["status"] in {"PENDING","RUNNING"}:
                time.sleep(15)
                update=safe_response(transport.call(fixed_command(WORKER_STATUS),b"",45))
                if update!=previous:
                    publish("BRIDGE_RELEASE_APPLY_STATUS",update)
                    previous=update
            if previous["status"]!="SUCCEEDED":
                return
            post_state=safe_response(transport.call(fixed_command(POST_START),b"",45),True)
            publish("BRIDGE_RELEASE_POST_STATUS",post_state)
            while post_state["status"] in {"PENDING","RUNNING"}:
                time.sleep(10)
                update=safe_response(transport.call(fixed_command(POST_STATUS),b"",30),True)
                if update!=post_state:
                    publish("BRIDGE_RELEASE_POST_STATUS",update)
                    post_state=update
        except Exception:
            print("BRIDGE_RELEASE_STATUS_UNKNOWN_NO_RETRY",flush=True)
    threading.Thread(target=watch,daemon=True).start()
