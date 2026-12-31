"""Explicit DSN-repair recovery attempt, preserving original native journal."""
import hashlib
import json
import re
import shlex
import threading
import time
from pathlib import Path
from . import release_apply as prior

ORIGINAL_OPERATION = prior.OPERATION
OPERATION = hashlib.sha256(("EFHC-DSN-REPAIR:" + ORIGINAL_OPERATION
                            + ":" + prior.SFX_SHA).encode()).hexdigest()[:32]
REQUEST = {**prior.REQUEST, "operation_id": OPERATION}
STATUS = {**prior.STATUS, "operation_id": OPERATION}
ORIGINAL_STATUS = prior.STATUS


def recovery_paths(script):
    return (script.replace('root / "apply-worker-state"', 'root / "recovery-worker-state"')
            .replace('root / "apply-worker-inbox"', 'root / "recovery-worker-inbox"')
            .replace('root / "apply-worker.py"', 'root / "recovery-worker.py"')
            .replace('root / "apply-postverify.py"', 'root / "recovery-postverify.py"')
            .replace('root / "apply-worker-ready"', 'root / "recovery-worker-ready"')
            .replace('root / "apply-worker.json"', 'root / "recovery-worker.json"')
            .replace('root / "apply-post"', 'root / "recovery-post"'))


# The original PREPARED claim remains the OWNER authorization; only the
# internal recovery attempt has a distinct ID. Never reset prior journal.
CHECK_REPAIR = r"""
repair = read_metadata(root / "db-dsn-repair.json")
expected = {"status": "REPAIRED", "operation_id": ORIGINAL_OPERATION,
            "generated_password_present": True, "template_dsn_password_empty": True,
            "both_staged_dsn_passwords_empty": True, "other_dsn_components_match": True,
            "only_two_dsn_lines_changed": True, "owner_values_unchanged": True,
            "canonical_runtime_preflight_pass": True}
if repair != expected:
    raise ValueError("verified exact repair required")
old_worker = root / "apply-worker.py"
safe(old_worker)
old_result = subprocess.run(["/usr/bin/python3", "-I", "-B", str(old_worker)],
                           input=pure(ORIGINAL_STATUS), stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, check=True, timeout=45,
                           env=COMMAND_ENV, close_fds=True)
if not 0 < len(old_result.stdout) <= 4096:
    raise ValueError("prior state unavailable")
previous = json.loads(old_result.stdout)
if (previous.get("operation_id") != ORIGINAL_OPERATION
        or previous.get("status") != "RECONCILE_REQUIRED"
        or previous.get("error_code") != "MUTATION_UNCERTAIN"
        or previous.get("release_sha") != SOURCE
        or previous.get("artifact_sha256") != SFX_SHA):
    raise ValueError("prior state mismatch")
# Initial recovery only: no application state was created by prior attempt.
# On startup restart, the recovery native journal is sole authority.
if not os.path.lexists(marker):
    for path in (release/"current",release/"shared/release.env",
                 release/"shared/compose-project",release/"update.state"):
        if os.path.lexists(path): raise ValueError("app state present")
    for directory in (release/"releases",release/"packages"):
        if any(directory.iterdir()): raise ValueError("app data present")
    safe(release/"shared/backup.key")
    for command in (["/usr/bin/docker","ps","-a","--filter","name=efhc","--format","{{.ID}}"],
                    ["/usr/bin/docker","volume","ls","--filter","name=efhc","--format","{{.Name}}"]):
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=15,check=True,env=COMMAND_ENV)
        if result.stdout.strip(): raise ValueError("runtime state present")
"""
INIT_RECOVERY = recovery_paths(prior.INIT_APPLY).replace(
    'claim != {**META, "operation_id": OPERATION, "status": "PREPARED"}',
    'claim != {**META, "operation_id": ORIGINAL_OPERATION, "status": "PREPARED"}'
).replace('safe(root / "owner-session.redeemed")',
          'safe(root / "owner-session.redeemed")\n' + CHECK_REPAIR)
WORKER_STATUS = recovery_paths(prior.WORKER_STATUS)
POST_START = recovery_paths(prior.POST_START)
POST_STATUS = recovery_paths(prior.POST_STATUS)
POST_WORK = recovery_paths(prior.POST_WORK)


def constants():
    pins={name:getattr(prior,name) for name in (
        "ROOT","SIGNED","SIGNED_SHA","SFX_SHA","SOURCE","FINGERPRINT",
        "KEYRING_SHA","SIGNATURE_SHA","VERIFIER_BLOB","META","VERSION",
        "DOMAIN","API","IP")}
    pins.update(OPERATION=OPERATION,REQUEST=REQUEST,STATUS=STATUS,
                ORIGINAL_OPERATION=ORIGINAL_OPERATION,ORIGINAL_STATUS=ORIGINAL_STATUS)
    return "\n".join(f"{k}={v!r}" for k,v in pins.items())+"\n"


def fixed_command(script):
    return "/usr/bin/python3 -I -B -c " + shlex.quote(constants()+script)


def worker_source():
    source=(Path(__file__).resolve().parent/"vps_worker.py").read_text("utf-8")
    original='CONFIG_PATH = Path("/etc/efhc-bridge/worker.json")'
    if source.count(original)!=1:
        raise ValueError("worker config contract")
    return source.replace(original,'CONFIG_PATH = Path("'+prior.ROOT+'/recovery-worker.json")')


def safe_response(raw,post=False):
    if post:
        return prior.safe_response(raw,True)
    data=json.loads(raw)
    if data.get("operation_id")!=OPERATION:
        raise ValueError("wrong recovery")
    prior.safe_response(json.dumps({**data,"operation_id":ORIGINAL_OPERATION}))
    return data


def publish(label,data):
    print(label+" "+json.dumps(data,separators=(",",":")),flush=True)


def start(control):
    transport=prior.transport_for(control)
    worker=worker_source()
    post=constants()+POST_WORK
    payload=json.dumps({"worker":worker,
                        "worker_sha":hashlib.sha256(worker.encode()).hexdigest(),
                        "post":post,"post_sha":hashlib.sha256(post.encode()).hexdigest()},
                       separators=(",",":")).encode()
    result=safe_response(transport.call(fixed_command(INIT_RECOVERY),payload,90))
    publish("BRIDGE_RELEASE_RECOVERY_STATUS",result)
    def watch():
        previous=result
        try:
            while previous["status"] in {"PENDING","RUNNING"}:
                time.sleep(15)
                update=safe_response(transport.call(fixed_command(WORKER_STATUS),b"",45))
                if update!=previous:
                    publish("BRIDGE_RELEASE_RECOVERY_STATUS",update)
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
            print("BRIDGE_RELEASE_RECOVERY_STATUS_UNKNOWN_NO_RETRY",flush=True)
    threading.Thread(target=watch,daemon=True).start()
