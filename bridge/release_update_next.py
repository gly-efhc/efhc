"""OWNER-authorized first SemVer update; native worker and immutable signed input."""
import hashlib
import json
import threading
import time
from . import release_apply as prior
from . import release_apply_recovery as recovery
from .signed_verify_worker import config as verify_config
from .signed_verify import verified_result

def config(raw):
    value=json.loads(raw)
    if not isinstance(value,dict) or set(value)!={"verified","expected"}:raise ValueError("update configuration")
    c=verify_config(json.dumps(value["expected"]))
    receipt=value["verified"]
    if c.get("version")!="1.0.1" or c.get("series")!="0002" or not verified_result(receipt,c).startswith("BRIDGE_SIGNED_VERIFY_PASS "):
        raise ValueError("unverified target")
    if receipt["keyring_sha256"]!=prior.KEYRING_SHA or c["fingerprint"]!=prior.FINGERPRINT:
        raise ValueError("trust mismatch")
    return c,receipt

COMMON=recovery.recovery_paths(prior.POST_COMMON)+r'''
import shutil,tarfile,tempfile
NEW_OP=hashlib.sha256(("EFHC-UPDATE:"+C["source_sha"]+":"+C["sfx_sha256"]).encode()).hexdigest()[:32]
NEW_REQUEST={"operation_id":NEW_OP,"target_id":META["target_id"],"action":"update",
             "release_sha":C["source_sha"],"artifact_sha256":C["sfx_sha256"]}
NEW_STATUS={"command":"status","operation_id":NEW_OP,"target_id":META["target_id"]}
stage_marker=root/"update-0002-preflight.json"
def new_worker(command):
    safe(worker);safe(config)
    result=subprocess.run(["/usr/bin/python3","-I","-B",str(worker)],input=pure(command),
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=45,env=COMMAND_ENV)
    if not 0<len(result.stdout)<=4096:raise ValueError("worker")
    value=json.loads(result.stdout)
    if value.get("operation_id")!=NEW_OP or value.get("target_id")!=META["target_id"]:raise ValueError("identity")
    return value
def active_is(version,source):
    link=release/"current"
    if not link.is_symlink():raise ValueError("current")
    actual=link.resolve(strict=True)
    if actual!=release/"releases"/version or (actual/"VERSION").read_text().strip()!=version:
        raise ValueError("active version")
    if json.loads((actual/"RELEASE_METADATA.json").read_bytes())!={"source_commit":source,"version":version}:
        raise ValueError("active source")
def stable_state():
    env=release/"shared/release.env";safe(env)
    project_file=release/"shared/compose-project";safe(project_file)
    project=project_file.read_text("ascii").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}",project):raise ValueError("project")
    def docker(args):
        out=subprocess.run(["/usr/bin/docker",*args],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=20,env=COMMAND_ENV).stdout.decode("ascii").splitlines()
        if len(out)!=1 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",out[0]):raise ValueError("db identity")
        return out[0]
    volume=docker(["volume","ls","--quiet","--filter","label=com.docker.compose.project="+project,
                   "--filter","label=com.docker.compose.volume=efhc_postgres_data"])
    db=docker(["ps","--filter","label=com.docker.compose.project="+project,
             "--filter","label=com.docker.compose.service=db","--format","{{.ID}}"])
    return {"env_sha256":digest(env),"project":project,"db_volume":volume,"db_container":db}
def check_files(folder):
    safe(folder,True)
    name="SFX_EFHC_"+C["series"]+".run"
    wanted={name,name+".sig",name+".sha256"}
    if {x.name for x in folder.iterdir()}!=wanted:raise ValueError("inbox layout")
    for item in wanted:safe(folder/item)
    if ((folder/name).stat().st_size!=C["sfx_bytes"] or digest(folder/name)!=C["sfx_sha256"]
        or digest(folder/(name+".sig"))!=RECEIPT["signature_sha256"]
        or (folder/(name+".sha256")).read_bytes()!=(C["sfx_sha256"]+"  "+name+"\n").encode()):
        raise ValueError("candidate digest")
    return name
def stage():
    if not successful_worker():raise ValueError("initial release not confirmed")
    active_is(VERSION,SOURCE)
    if os.path.lexists(release/"shared/domain-change.pending"):raise ValueError("pending configuration")
    stable=stable_state()
    sign_dir=Path("/var/lib/efhc-build-artifacts")/C["claim"]/"signing"
    safe(sign_dir,True);archive=sign_dir/"signed.tar.gz";safe(archive)
    if archive.stat().st_size!=C["signed_size"] or digest(archive)!=C["signed_sha256"]:
        raise ValueError("archive pin")
    if read_metadata(sign_dir/"verification.json")!=RECEIPT:raise ValueError("verification pin")
    keyring=bundle/"RELEASE-trusted.gpg";safe(keyring)
    if digest(keyring)!=KEYRING_SHA or RECEIPT["keyring_sha256"]!=KEYRING_SHA:raise ValueError("keyring pin")
    safe(inbox,True);destination=inbox/C["sfx_sha256"]
    if os.path.lexists(stage_marker):
        receipt=read_metadata(stage_marker)
        if receipt!={"operation_id":NEW_OP,"artifact_sha256":C["sfx_sha256"],"source_sha":C["source_sha"],"compatible":True,**stable}:raise ValueError("staging changed")
        check_files(destination);return
    if os.path.lexists(destination):raise ValueError("untracked staged candidate")
    name="SFX_EFHC_"+C["series"]+".run";wanted={name,name+".sig",name+".sha256"}
    with tempfile.TemporaryDirectory(prefix=".verified-update-",dir=inbox) as work:
        stage=Path(work)/"candidate";stage.mkdir(mode=0o700)
        zip_name="EFHC_Bot_v"+C["version"].replace(".","_")+".zip"
        allow=wanted|{zip_name+".sha256","SFX_MANIFEST.json","PACKAGING_EVIDENCE.json",
            "SOURCE_PROVENANCE.json","sfx_verify.py","RELEASE-trusted.gpg",
            "RELEASE-fingerprint.txt","SIGNING_EVIDENCE.json"}
        seen=set()
        with tarfile.open(archive,"r|gz") as tar:
            for member in tar:
                if member.name not in allow or member.name in seen or not member.isfile() or not 0<member.size<=128*1024*1024:
                    raise ValueError("archive member")
                seen.add(member.name)
                if member.name not in wanted:continue
                if member.size>(C["sfx_bytes"] if member.name==name else 1024*1024):raise ValueError("member size")
                src=tar.extractfile(member)
                if src is None:raise ValueError("member")
                with os.fdopen(os.open(stage/member.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"wb") as out:
                    shutil.copyfileobj(src,out,65536);out.flush();os.fsync(out.fileno())
        if seen!=allow:raise ValueError("archive incomplete")
        check_files(stage)
        updater=release/"bin/efhc-update"
        if not updater.is_symlink() or updater.resolve(strict=True)!=release/"releases"/VERSION/"scripts/release/efhc-update":
            raise ValueError("updater")
        run=subprocess.run([str(updater),"check","--from",str(stage/name),"--checksum",str(stage/(name+".sha256")),
            "--signature",str(stage/(name+".sig")),"--keyring",str(keyring),"--fingerprint",FINGERPRINT],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=120,env=COMMAND_ENV)
        if ("COMPATIBLE: "+VERSION+" -> "+C["version"]+".") not in run.stdout.decode("utf-8"):raise ValueError("compatibility unproven")
        if stable_state()!=stable:raise ValueError("concurrent runtime change")
        active_is(VERSION,SOURCE)
        os.rename(stage,destination);sync_dir(inbox)
        put(stage_marker,pure({"operation_id":NEW_OP,"artifact_sha256":C["sfx_sha256"],"source_sha":C["source_sha"],"compatible":True,**stable}));sync_dir(root)
def post():
    report=read_metadata(stage_marker)
    active_is(C["version"],C["source_sha"])
    stable=stable_state()
    if any(report[k]!=stable[k] for k in ("env_sha256","project","db_volume","db_container")):raise ValueError("state changed")
    return {"db_unchanged":True,"env_unchanged":True,"compatible_preflight":True}
'''
PREPARE=COMMON+r'''
stage()
print(json.dumps({"status":"STAGED_COMPATIBLE","operation_id":NEW_OP},separators=(",",":")))
'''
START=COMMON+r'''
status=new_worker(NEW_STATUS)
if status["status"]=="NOT_FOUND":
    stage()
    status=new_worker({"command":"submit","request":NEW_REQUEST})
print(json.dumps(status,separators=(",",":")))
'''
STATUS=COMMON+r'''
status=new_worker(NEW_STATUS)
print(json.dumps(status,separators=(",",":")))
'''
POST=COMMON+r'''
status=new_worker(NEW_STATUS)
if status.get("status")!="SUCCEEDED" or status.get("observed_release_sha")!=C["source_sha"] or status.get("observed_version")!=C["version"] or status.get("health_ok") is not True:
    raise ValueError("update not confirmed")
print(json.dumps(post(),separators=(",",":")))
'''

def read_result(raw,c):
    data=json.loads(raw)
    allowed={"operation_id","target_id","status","action","release_sha","artifact_sha256",
             "observed_release_sha","observed_version","health_ok","error_code"}
    op=hashlib.sha256(("EFHC-UPDATE:"+c["source_sha"]+":"+c["sfx_sha256"]).encode()).hexdigest()[:32]
    if (not isinstance(data,dict) or set(data)-allowed or data.get("operation_id")!=op
            or data.get("target_id")!=prior.META["target_id"]
            or data.get("status") not in {"NOT_FOUND","PENDING","RUNNING","FAILED","RECONCILE_REQUIRED","SUCCEEDED"}):
        raise ValueError("native status")
    if data["status"]!="NOT_FOUND" and (data.get("action")!="update" or data.get("release_sha")!=c["source_sha"] or data.get("artifact_sha256")!=c["sfx_sha256"]):
        raise ValueError("operation pins")
    if data["status"]=="SUCCEEDED" and (data.get("observed_release_sha")!=c["source_sha"] or data.get("observed_version")!=c["version"] or data.get("health_ok") is not True):
        raise ValueError("readback")
    return data

def start(control,raw,apply=False):
    try:
        c,receipt=config(raw)
        prefix="C="+repr(c)+"\nRECEIPT="+repr(receipt)+"\n"
        transport=prior.transport_for(control)
        if not apply:
            result=json.loads(transport.call(recovery.fixed_command(prefix+PREPARE),b"",180))
            if result.get("status")!="STAGED_COMPATIBLE" or set(result)!={"status","operation_id"}:raise ValueError("prepare")
            recovery.publish("BRIDGE_RELEASE_UPDATE_PREPARE",result)
            return
        result=read_result(transport.call(recovery.fixed_command(prefix+START),b"",180),c)
        recovery.publish("BRIDGE_RELEASE_UPDATE_STATUS",result)
        def watch():
            current=result
            try:
                while current["status"] in {"PENDING","RUNNING"}:
                    time.sleep(15)
                    new=read_result(transport.call(recovery.fixed_command(prefix+STATUS),b"",60),c)
                    if new!=current:
                        recovery.publish("BRIDGE_RELEASE_UPDATE_STATUS",new)
                        current=new
                if current["status"]=="SUCCEEDED":
                    proof=json.loads(transport.call(recovery.fixed_command(prefix+POST),b"",60))
                    if proof!={"db_unchanged":True,"env_unchanged":True,"compatible_preflight":True}:raise ValueError("preservation")
                    recovery.publish("BRIDGE_RELEASE_UPDATE_POST",proof)
            except Exception:
                print("BRIDGE_RELEASE_UPDATE_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:
        print("BRIDGE_RELEASE_UPDATE_UNKNOWN_NO_RETRY",flush=True)
