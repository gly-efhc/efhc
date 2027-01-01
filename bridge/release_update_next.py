"""OWNER-authorized sequential updates; fixed worker and signed input."""
import hashlib
import json
import threading
import time
from . import release_apply as prior
from . import release_apply_recovery as recovery
from .signed_verify_worker import config as verify_config
from .signed_verify import verified_result

# Explicit OWNER-authorized second sequential release. Hashes only.
PRIOR_VERSION = "1.0.1"
PRIOR_SOURCE = "7b9e2eaa450541bba45ad806a4b9ac2449f175a0"
PRIOR_ARTIFACT = "eebcc0ba677236295a1f4f6e32c6129ee85259a9f5d8c9abc352f81519680b7c"
PRIOR_OPERATION = "393341f20ad491b87cdb4e6e271b643b"
APPROVED_TARGET = {
    "version": "1.0.2", "series": "0004",
    "source_sha": "79bf02dd94115f25bb1ef5d1368e830ebde75d03",
    "sfx_sha256": "ca91846a1152e176dd77ee2d28d401e3084833f93c8a791d8500383461a7cbba",
    "signed_sha256": "2555de4b98d06ea2235d1b09cf917b19fcda56d4ce357c8364497f1d32ae5bc7",
    "signed_size": 11352802,
    "claim": "c93ae574bd3d3d5a19c74e6a63b4efa6d05a5e71473d3131c4856c4723f85a8e",
    "manifest_sha256": "ff7a0f3d49594c624d565c930ef248e4a4756fc50d526b7618e23d2e4e048f39",
    "inner_zip_sha256": "cbcb88d941027e10677802a2a909c8cb1fd152c53c45115b9f10b75e3c704142",
}
APPROVED_SIGNATURE = "7f69e6709172369916e84518b6908b48a650ced4cebc3ac579d9e2ae2e7624f9"

def is_additive(c):
    return c.get("version") == APPROVED_TARGET["version"] and c.get("series") == APPROVED_TARGET["series"]

def config(raw):
    value=json.loads(raw)
    if not isinstance(value,dict) or set(value)!={"verified","expected"}:raise ValueError("update configuration")
    c=verify_config(json.dumps(value["expected"]))
    receipt=value["verified"]
    legacy = c.get("version") == PRIOR_VERSION and c.get("series") == "0002"
    additive = is_additive(c) and all(c.get(k) == v for k,v in APPROVED_TARGET.items())
    if (not (legacy or additive)
            or not verified_result(receipt,c).startswith("BRIDGE_SIGNED_VERIFY_PASS ")
            or (additive and receipt["signature_sha256"] != APPROVED_SIGNATURE)):
        raise ValueError("unverified target")
    if receipt["keyring_sha256"]!=prior.KEYRING_SHA or c["fingerprint"]!=prior.FINGERPRINT:
        raise ValueError("trust mismatch")
    return c,receipt

COMMON=recovery.recovery_paths(prior.POST_COMMON)+r'''
import base64,shutil,tarfile,tempfile
NEW_OP=hashlib.sha256(("EFHC-UPDATE:"+C["source_sha"]+":"+C["sfx_sha256"]).encode()).hexdigest()[:32]
NEW_REQUEST={"operation_id":NEW_OP,"target_id":META["target_id"],"action":"update",
             "release_sha":C["source_sha"],"artifact_sha256":C["sfx_sha256"]}
NEW_STATUS={"command":"status","operation_id":NEW_OP,"target_id":META["target_id"]}
stage_marker=root/("update-"+C["series"]+"-preflight.json")
ACTIVE_VERSION,ACTIVE_SOURCE=(PRIOR_VERSION,PRIOR_SOURCE) if ADDITIVE else (VERSION,SOURCE)
def worker_call(command,operation):
    safe(worker);safe(config)
    result=subprocess.run(["/usr/bin/python3","-I","-B",str(worker)],input=pure(command),
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=45,env=COMMAND_ENV)
    if not 0<len(result.stdout)<=4096:raise ValueError("worker")
    value=json.loads(result.stdout)
    if value.get("operation_id")!=operation or value.get("target_id")!=META["target_id"]:raise ValueError("identity")
    return value
def new_worker(command):
    return worker_call(command,NEW_OP)
def prior_update_ok():
    if not ADDITIVE:return True
    old=worker_call({"command":"status","operation_id":PRIOR_OPERATION,"target_id":META["target_id"]},PRIOR_OPERATION)
    return (old.get("status")=="SUCCEEDED" and old.get("action")=="update"
            and old.get("release_sha")==PRIOR_SOURCE and old.get("artifact_sha256")==PRIOR_ARTIFACT
            and old.get("observed_release_sha")==PRIOR_SOURCE and old.get("observed_version")==PRIOR_VERSION
            and old.get("health_ok") is True)
def active_is(version,source):
    link=release/"current"
    if not link.is_symlink():raise ValueError("current")
    actual=link.resolve(strict=True)
    if actual!=release/"releases"/version or (actual/"VERSION").read_text().strip()!=version:
        raise ValueError("active version")
    if json.loads((actual/"RELEASE_METADATA.json").read_bytes())!={"source_commit":source,"version":version}:
        raise ValueError("active source")
MASTER=b"TON_PROVIDER_SECRETS_ENCRYPTION_KEY"
CREDENTIAL_FIELDS=(MASTER,b"SECRET_KEY",b"ADS_SECRETS_ENCRYPTION_KEY")
def env_proof(data):
    if len(data)>1024*1024:raise ValueError("env bound")
    values={};other=[]
    for line in data.splitlines(keepends=True):
        identity=None
        for key in CREDENTIAL_FIELDS:
            match=re.fullmatch(rb"[ \t]*(?:export[ \t]+)?"+key+rb"[ \t]*=(.*)",line.rstrip(b"\r\n"))
            if match:
                if key in values:raise ValueError("duplicate env assignment")
                value=match[1].strip()
                if value.startswith((b"'",b'"')):
                    if len(value)<2 or value[-1:]!=value[:1]:raise ValueError("invalid env assignment")
                    value=value[1:-1]
                values[key]=value;identity=key
                break
        if identity!=MASTER:other.append(line)
    master=values.get(MASTER,b"")
    if master:
        if (not re.fullmatch(rb"[A-Za-z0-9_-]{43}=",master)
            or base64.urlsafe_b64encode(base64.urlsafe_b64decode(master))!=master
            or master in {values.get(k) for k in CREDENTIAL_FIELDS[1:]}):
            raise ValueError("invalid independent master")
    unchanged=b"".join(other)
    if unchanged and not unchanged.endswith((b"\n",b"\r")):unchanged+=b"\n"
    return {"env_sha256":hashlib.sha256(data).hexdigest(),
            "env_other_sha256":hashlib.sha256(unchanged).hexdigest(),
            "ton_master_present":bool(master)}
def env_preserved(before,after):
    if not ADDITIVE:
        if before["env_sha256"]!=after["env_sha256"]:raise ValueError("env changed")
        return {"env_unchanged":True}
    if before["env_other_sha256"]!=after["env_other_sha256"] or not after["ton_master_present"]:
        raise ValueError("env changed")
    added=not before["ton_master_present"]
    if not added and before["env_sha256"]!=after["env_sha256"]:
        raise ValueError("existing master changed")
    if added and before["env_sha256"]==after["env_sha256"]:
        raise ValueError("master not generated")
    return {"env_unchanged":not added,"env_values_preserved":True,"ton_master_added":added}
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
    proof={"env_sha256":digest(env)}
    if ADDITIVE:
        with os.fdopen(os.open(env,os.O_RDONLY|os.O_NOFOLLOW),"rb") as source:
            st=os.fstat(source.fileno())
            if st.st_uid!=0 or st.st_mode&0o077 or not stat.S_ISREG(st.st_mode):raise ValueError("env path")
            proof=env_proof(source.read(1024*1024+1))
    return {**proof,"project":project,"db_volume":volume,"db_container":db}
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
    if not successful_worker() or not prior_update_ok():raise ValueError("prior release not confirmed")
    active_is(ACTIVE_VERSION,ACTIVE_SOURCE)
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
        if not updater.is_symlink() or updater.resolve(strict=True)!=release/"releases"/ACTIVE_VERSION/"scripts/release/efhc-update":
            raise ValueError("updater")
        run=subprocess.run([str(updater),"check","--from",str(stage/name),"--checksum",str(stage/(name+".sha256")),
            "--signature",str(stage/(name+".sig")),"--keyring",str(keyring),"--fingerprint",FINGERPRINT],
            stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,timeout=120,env=COMMAND_ENV)
        if ("COMPATIBLE: "+ACTIVE_VERSION+" -> "+C["version"]+".") not in run.stdout.decode("utf-8"):raise ValueError("compatibility unproven")
        if stable_state()!=stable:raise ValueError("concurrent runtime change")
        active_is(ACTIVE_VERSION,ACTIVE_SOURCE)
        os.rename(stage,destination);sync_dir(inbox)
        put(stage_marker,pure({"operation_id":NEW_OP,"artifact_sha256":C["sfx_sha256"],"source_sha":C["source_sha"],"compatible":True,**stable}));sync_dir(root)
def post():
    report=read_metadata(stage_marker)
    if (report.get("operation_id")!=NEW_OP or report.get("artifact_sha256")!=C["sfx_sha256"]
            or report.get("source_sha")!=C["source_sha"] or report.get("compatible") is not True):
        raise ValueError("preflight proof")
    active_is(C["version"],C["source_sha"])
    stable=stable_state()
    if any(report[k]!=stable[k] for k in ("project","db_volume","db_container")):raise ValueError("state changed")
    return {"db_unchanged":True,**env_preserved(report,stable),"compatible_preflight":True}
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
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":is_additive(c),
              "PRIOR_VERSION":PRIOR_VERSION,"PRIOR_SOURCE":PRIOR_SOURCE,
              "PRIOR_ARTIFACT":PRIOR_ARTIFACT,"PRIOR_OPERATION":PRIOR_OPERATION}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        transport=prior.transport_for(control)
        if not apply:
            result=json.loads(transport.call(recovery.fixed_command(prefix+PREPARE),b"",180))
            op=hashlib.sha256(("EFHC-UPDATE:"+c["source_sha"]+":"+c["sfx_sha256"]).encode()).hexdigest()[:32]
            if result!={"status":"STAGED_COMPATIBLE","operation_id":op}:raise ValueError("prepare")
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
                    legacy={"db_unchanged":True,"env_unchanged":True,"compatible_preflight":True}
                    allowed=(dict(legacy,env_values_preserved=True,ton_master_added=False),
                             dict(legacy,env_unchanged=False,env_values_preserved=True,ton_master_added=True)) if is_additive(c) else (legacy,)
                    if proof not in allowed:raise ValueError("preservation")
                    recovery.publish("BRIDGE_RELEASE_UPDATE_POST",proof)
            except Exception:
                print("BRIDGE_RELEASE_UPDATE_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:
        print("BRIDGE_RELEASE_UPDATE_UNKNOWN_NO_RETRY",flush=True)
