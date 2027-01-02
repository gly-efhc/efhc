"""Exact approved series0006 update orchestration, independent of legacy route."""
import hashlib
import json
import threading
import time

from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as legacy
from . import release_series_next as series
from . import release_series_preflight as preflight

# This is the user's exact ordinary RELEASE installation request.
INSTALL_APPROVAL = "Sentinel_7a17b7244c548191a637a71d4495a3a3"
NEW_WORKER_SHA = "3e0c645faf31bcd128c2c384b421080de1f9aec2d31eefe677706637200c7d62"

# The protected worker replacement is a separate, explicitly authorized
# operation, bound to the exact OWNER picker answer.
MIGRATION_APPROVAL = "Sentinel_efe2ed8c155c8191b3cb470075932add"

WORKER_CHECK = preflight.WORKER_ONLY.rsplit("print(json.dumps(verify_prior()",1)[0]
FULL_CHECK = preflight.READ_ONLY.rsplit("print(json.dumps(verify_prior()",1)[0]

MIGRATE = r'''
p=json.loads(sys.stdin.buffer.read(65537))
if set(p)!={"worker","sha256"} or type(p["worker"]) is not str:
    raise ValueError("worker payload")
source=p["worker"].encode("utf-8")
if (len(source)>65536 or p["sha256"]!=NEW_WORKER_SHA
    or hashlib.sha256(source).hexdigest()!=NEW_WORKER_SHA):
    raise ValueError("worker source pin")
compile(source,str(worker),"exec")
journal=state/"state.json";state_lock=state/"state.lock";execution=state/"execution.lock"
for path in (journal,config,state_lock,execution,worker):safe(path)
before=(digest(journal),digest(config))
proof=verify_prior()
if proof!={"status":"PASS","worker_sha256":EXPECTED_OLD_WORKER,
          "journal_idle":True,"prior_receipt":True}:
    raise ValueError("prior worker")
with os.fdopen(os.open(execution,os.O_RDONLY|os.O_NOFOLLOW),"rb") as exec_guard:
    fcntl.flock(exec_guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
    with os.fdopen(os.open(state_lock,os.O_RDONLY|os.O_NOFOLLOW),"rb") as state_guard:
        fcntl.flock(state_guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if digest(worker)!=EXPECTED_OLD_WORKER:
            raise ValueError("worker changed")
        data=json.loads(journal.read_bytes())
        if data.get("active") is not None:
            raise ValueError("busy worker")
        if (digest(journal),digest(config))!=before:
            raise ValueError("worker state changed")
        if stat.S_IMODE(worker.lstat().st_mode)!=0o600:
            raise ValueError("worker mode")
        next_worker=root/".series-worker-next"
        put(next_worker,source)
        if digest(next_worker)!=NEW_WORKER_SHA:
            raise ValueError("candidate worker")
        os.replace(next_worker,worker);sync_dir(root)
        safe(worker)
        if digest(worker)!=NEW_WORKER_SHA or (digest(journal),digest(config))!=before:
            raise ValueError("worker migration uncertain")
print(json.dumps({"status":"MIGRATED","worker_sha256":NEW_WORKER_SHA,
    "journal_unchanged":True,"config_unchanged":True,"application_unchanged":True},
    separators=(",",":")))
'''

UPDATE_COMMON = r'''
def full_preflight():
    proof=verify_prior()
    if proof!={"status":"PASS","worker_sha256":NEW_WORKER_SHA,"journal_idle":True,
        "prior_receipt":True,"retained_package":True,"verified_backup":True,
        "signed_compatibility":True,"active_identity":PREVIOUS["version"],
        "target_identity":C["version"]+"."+C["series"]}:
        raise ValueError("series preflight")
def stage_numbered():
    if digest(worker)!=NEW_WORKER_SHA:raise ValueError("worker not migrated")
    full_preflight()
    stable=stable_state();safe(inbox,True)
    marker=root/("update-"+C["series"]+"-preflight.json")
    destination=inbox/C["sfx_sha256"]
    expected={"operation_id":NEW_OP,"artifact_sha256":C["sfx_sha256"],
        "source_sha":C["source_sha"],"compatible":True,**stable}
    if os.path.lexists(marker):
        if read_metadata(marker)!=expected:raise ValueError("preflight changed")
        check_files(destination);return
    if os.path.lexists(destination):raise ValueError("untracked candidate")
    signing=Path("/var/lib/efhc-build-artifacts")/C["claim"]/"signing"
    safe(signing,True);archive=signing/"signed.tar.gz";safe(archive)
    if (archive.stat().st_size!=C["signed_size"] or digest(archive)!=C["signed_sha256"]
        or read_metadata(signing/"verification.json")!=RECEIPT):
        raise ValueError("candidate pin")
    name="SFX_EFHC_"+C["series"]+".run";wanted={name,name+".sig",name+".sha256"}
    zip_name="EFHC_Bot_v"+(C["version"]+"."+C["series"]).replace(".","_")+".zip"
    allow=wanted|{zip_name+".sha256","SFX_MANIFEST.json","PACKAGING_EVIDENCE.json",
        "SOURCE_PROVENANCE.json","sfx_verify.py","RELEASE-trusted.gpg",
        "RELEASE-fingerprint.txt","SIGNING_EVIDENCE.json"}
    with tempfile.TemporaryDirectory(prefix=".series-stage-",dir=inbox) as scratch:
        folder=Path(scratch)/"candidate";folder.mkdir(mode=0o700);seen=set()
        with tarfile.open(archive,"r|gz") as stream:
            for member in stream:
                if (member.name not in allow or member.name in seen or not member.isfile()
                    or not 0<member.size<=128*1024*1024):
                    raise ValueError("candidate member")
                seen.add(member.name)
                if member.name not in wanted:continue
                if member.size>(C["sfx_bytes"] if member.name==name else 1024*1024):
                    raise ValueError("candidate bound")
                source=stream.extractfile(member)
                if source is None:raise ValueError("candidate member")
                with os.fdopen(os.open(folder/member.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"wb") as out:
                    shutil.copyfileobj(source,out,65536);out.flush();os.fsync(out.fileno())
        if seen!=allow:raise ValueError("candidate inventory")
        check_files(folder)
        if stable_state()!=stable:raise ValueError("concurrent runtime change")
        active_is(PREVIOUS["version"],PREVIOUS["source_sha"])
        os.rename(folder,destination);sync_dir(inbox)
        put(marker,pure(expected));sync_dir(root)
def post_numbered():
    marker=root/("update-"+C["series"]+"-preflight.json")
    report=read_metadata(marker)
    if (report.get("operation_id")!=NEW_OP or report.get("artifact_sha256")!=C["sfx_sha256"]
        or report.get("source_sha")!=C["source_sha"] or report.get("compatible") is not True):
        raise ValueError("preflight proof")
    identity=C["version"]+"."+C["series"]
    active=release/"current"
    if not active.is_symlink() or active.resolve(strict=True)!=release/"releases"/identity:
        raise ValueError("active identity")
    actual=active.resolve(strict=True)
    predecessor={"version":PREVIOUS["version"],"series":PREVIOUS["series"],
        "source_commit":PREVIOUS["source_sha"],"zip_sha256":PREVIOUS["inner_zip_sha256"],
        "manifest_sha256":PREVIOUS["manifest_sha256"],"signer_fingerprint":FINGERPRINT}
    metadata=json.loads((actual/"RELEASE_METADATA.json").read_bytes())
    if (metadata!={"version":C["version"],"series":C["series"],
        "source_commit":C["source_sha"],"legacy_predecessor":predecessor}
        or (actual/"VERSION").read_text().strip()!=C["version"]):
        raise ValueError("active metadata")
    package=release/"packages"/("EFHC_Bot_v"+identity.replace(".","_")+".zip")
    checksum=package.with_suffix(package.suffix+".sha256");safe(package);safe(checksum)
    if (digest(package)!=C["inner_zip_sha256"] or
        checksum.read_bytes()!=(C["inner_zip_sha256"]+"  "+package.name+"\n").encode()):
        raise ValueError("retained numbered package")
    stable=stable_state()
    if any(report[k]!=stable[k] for k in ("project","db_volume","db_container","env_sha256")):
        raise ValueError("state changed")
    # Independently verify a fresh predecessor backup after the recorded
    # preflight. A newer routine backup of 0006 must not hide it.
    directory=release/"backups";safe(directory,True)
    archives=sorted((x for x in directory.iterdir() if re.fullmatch(
        r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9]+\.tar\.gz\.enc",x.name)),reverse=True)
    verified=False
    for archive in archives[:10]:
        try:
            if verify_fresh_backup(report,marker.stat().st_mtime,archive):
                verified=True;break
        except (ValueError,OSError,subprocess.SubprocessError,tarfile.TarError):
            continue
    if not verified:raise ValueError("fresh predecessor backup missing")
    return {"status":"SUCCESS","active_release_id":identity,"active_source":C["source_sha"],
        "db_unchanged":True,"env_unchanged":True,"prior_verified_backup":True,"runtime_healthy":True}
'''
START = UPDATE_COMMON+r'''
status=new_worker(NEW_STATUS)
if status["status"]=="NOT_FOUND":
    stage_numbered()
    status=new_worker({"command":"submit","request":NEW_REQUEST})
print(json.dumps(status,separators=(",",":")))
'''
STATUS = r'''
print(json.dumps(new_worker(NEW_STATUS),separators=(",",":")))
'''
POST = UPDATE_COMMON+r'''
status=new_worker(NEW_STATUS)
if (status.get("status")!="SUCCEEDED" or status.get("observed_release_sha")!=C["source_sha"]
    or status.get("observed_release_id")!=C["version"]+"."+C["series"]
    or status.get("health_ok") is not True):
    raise ValueError("numbered update not confirmed")
print(json.dumps(post_numbered(),separators=(",",":")))
'''


def pins(c, receipt, migrated):
    return (preflight.prefix(c,receipt)+"NEW_WORKER_SHA="+repr(NEW_WORKER_SHA)+"\n"
            +("EXPECTED_OLD_WORKER="+repr(NEW_WORKER_SHA)+"\n" if migrated else ""))


def migrate(control, raw, approval):
    if MIGRATION_APPROVAL is None or approval != MIGRATION_APPROVAL:
        raise ValueError("separate OWNER worker replacement approval required")
    c,receipt=series.configured_candidate(raw)
    source=recovery.worker_source()
    if hashlib.sha256(source.encode()).hexdigest()!=NEW_WORKER_SHA:
        raise ValueError("worker source differs")
    payload=json.dumps({"worker":source,"sha256":NEW_WORKER_SHA},separators=(",",":")).encode()
    response=json.loads(prior.transport_for(control).call(recovery.fixed_command(
        pins(c,receipt,False)+legacy.COMMON+WORKER_CHECK+MIGRATE),payload,90))
    if response!={"status":"MIGRATED","worker_sha256":NEW_WORKER_SHA,
        "journal_unchanged":True,"config_unchanged":True,"application_unchanged":True}:
        raise ValueError("migration uncertain")
    recovery.publish("BRIDGE_SERIES_WORKER_MIGRATION",response)


def start(control,raw,approval):
    try:
        if approval!=INSTALL_APPROVAL:raise ValueError("OWNER installation required")
        c,receipt=series.configured_candidate(raw)
        prefix=pins(c,receipt,True)
        transport=prior.transport_for(control)
        def call(script,timeout):
            return transport.call(recovery.fixed_command(prefix+legacy.COMMON+FULL_CHECK+script),b"",timeout)
        result=series.read_result(call(START,300),c,prior.META["target_id"])
        recovery.publish("BRIDGE_SERIES_UPDATE_STATUS",result)
        def watch():
            current=result
            try:
                while current["status"] in {"PENDING","RUNNING"}:
                    time.sleep(15)
                    newer=series.read_result(call(STATUS,60),c,prior.META["target_id"])
                    if newer!=current:
                        recovery.publish("BRIDGE_SERIES_UPDATE_STATUS",newer);current=newer
                if current["status"]=="SUCCEEDED":
                    proof=json.loads(call(POST,240))
                    series.post_proof(proof,c)
                    recovery.publish("BRIDGE_SERIES_UPDATE_POST",proof)
            except Exception:
                print("BRIDGE_SERIES_UPDATE_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:
        print("BRIDGE_SERIES_UPDATE_UNKNOWN_NO_RETRY",flush=True)
