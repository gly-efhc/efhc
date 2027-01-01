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

# Second immutable package is authorized only after the original stage failed
# before commit. Filled from the signed verification receipt, never guessed.
RECOVERY_TARGET = {
    "version": "1.0.2", "series": "0005",
    "source_sha": "25ea6bc3c41f45a7c0150e5a5bea912e6f3228a7",
    "source_tree": "30c52f5721eb4f874c301428f15b618787de3b9e",
    "sfx_sha256": "ee48784759f66c151ec5d5461880199a814702dd3e953d9c8f3e60e2a397df80",
    "sfx_bytes": 11518375,
    "signed_sha256": "28aa0088c5e5018687f289aff5851f28b3a7dd8706d2488215c6df56f6d74759",
    "signed_size": 11353140,
    "claim": "cc265e9358180ba9a71f920f6512ed51e88923957aa9f80a33f24a41b76fc157",
    "manifest_sha256": "aaa59ad16e1fa26ebdae855b36331d37f763c90dff0ff07169ac2b056266c7b0",
    "inner_zip_sha256": "341a332eca5cf685326c0777600cbaaa4a5e5da4f9ad95a4bdc803b4bcf2fbc2",
    "inner_zip_bytes": 11474119,
}
RECOVERY_SIGNATURE = "0ce4aa9c082516b748461856ebb16df0a5e77572bee445307c36bb98a9a0b771"
FAILED_OPERATION = "d48da8b55d267629429d49efb436791b"

def is_recovery(c):
    return c.get("version") == RECOVERY_TARGET["version"] and c.get("series") == RECOVERY_TARGET["series"]

def is_additive(c):
    return is_recovery(c) or (c.get("version") == APPROVED_TARGET["version"] and c.get("series") == APPROVED_TARGET["series"])

def config(raw):
    value=json.loads(raw)
    if not isinstance(value,dict) or set(value)!={"verified","expected"}:raise ValueError("update configuration")
    c=verify_config(json.dumps(value["expected"]))
    receipt=value["verified"]
    legacy = c.get("version") == PRIOR_VERSION and c.get("series") == "0002"
    target=RECOVERY_TARGET if is_recovery(c) else APPROVED_TARGET
    signature=RECOVERY_SIGNATURE if is_recovery(c) else APPROVED_SIGNATURE
    additive = is_additive(c) and all(c.get(k) == v for k,v in target.items())
    if (not (legacy or additive)
            or not verified_result(receipt,c).startswith("BRIDGE_SIGNED_VERIFY_PASS ")
            or (additive and receipt["signature_sha256"] != signature)):
        raise ValueError("unverified target")
    if receipt["keyring_sha256"]!=prior.KEYRING_SHA or c["fingerprint"]!=prior.FINGERPRINT:
        raise ValueError("trust mismatch")
    return c,receipt

COMMON=recovery.recovery_paths(prior.POST_COMMON)+r'''
import base64,shutil,tarfile,tempfile,time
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
def failed_reconciliation_receipt(stable,record):
    path=root/("update-"+FAILED_SERIES+"-reconciliation.json")
    receipt=read_metadata(path)
    if not isinstance(receipt,dict) or set(receipt)!={"schema","decision","owner_approval","prior_version","prior_source","original_record","next_request","stable"}:
        raise ValueError("reconciliation receipt shape")
    old=receipt["original_record"]
    request={"operation_id":FAILED_OPERATION,"target_id":META["target_id"],"action":"update",
             "release_sha":FAILED_SOURCE,"artifact_sha256":FAILED_ARTIFACT}
    if (receipt["schema"]!=1 or receipt["decision"]!="CONFIRMED_PRECOMMIT_FAILURE"
            or not isinstance(receipt["owner_approval"],str) or not re.fullmatch(r"Sentinel_[0-9a-f]{32}",receipt["owner_approval"])
            or receipt["prior_version"]!=PRIOR_VERSION or receipt["prior_source"]!=PRIOR_SOURCE
            or receipt["next_request"]!=NEW_REQUEST or receipt["stable"]!=stable
            or not isinstance(old,dict) or old.get("request")!=request
            or old.get("status")!="RECONCILE_REQUIRED" or old.get("error_code")!="MUTATION_UNCERTAIN"
            or record.get("status")!="FAILED" or record.get("error_code")!="MUTATION_UNCERTAIN"
            or {k:v for k,v in old.items() if k not in {"status","updated"}}!={k:v for k,v in record.items() if k not in {"status","updated"}}
            or type(old.get("updated")) not in (int,float) or type(record.get("updated")) not in (int,float)
            or record["updated"]<old["updated"]):
        raise ValueError("reconciliation receipt mismatch")
    return receipt
def recovery_evidence(stable):
    if not RECOVERY:return
    journal=state/"state.json";safe(journal)
    if journal.stat().st_size>4*1024*1024:raise ValueError("journal bound")
    entries=json.loads(journal.read_bytes())
    record=entries["operations"][FAILED_OPERATION]
    failed_request={"operation_id":FAILED_OPERATION,"target_id":META["target_id"],"action":"update",
                    "release_sha":FAILED_SOURCE,"artifact_sha256":FAILED_ARTIFACT}
    if (entries.get("active") is not None or record.get("request")!=failed_request
            or record.get("status")!="FAILED" or record.get("error_code")!="MUTATION_UNCERTAIN"):
        raise ValueError("failed operation not reconciled")
    failed_reconciliation_receipt(stable,record)
    update_state=release/"update.state";safe(update_state)
    if (update_state.stat().st_size>1024
            or update_state.read_text().splitlines()!=["FAILED_BEFORE_COMMIT","from="+PRIOR_VERSION,"to="+C["version"]]):
        raise ValueError("failed commit phase")
    marker=read_metadata(root/("update-"+FAILED_SERIES+"-preflight.json"))
    if marker!={"operation_id":FAILED_OPERATION,"artifact_sha256":FAILED_ARTIFACT,"source_sha":FAILED_SOURCE,"compatible":True,**stable}:
        raise ValueError("prior runtime changed")
    if stable.get("ton_master_present") is not False:raise ValueError("prior credential state")
    package=release/"packages"/("EFHC_Bot_v"+C["version"].replace(".","_")+".zip")
    if any(os.path.lexists(p) for p in (package,Path(str(package)+".sha256"),release/"releases"/C["version"])):
        raise ValueError("target version already retained")
    sql=("SELECT json_build_object('revision',(SELECT max(version_num) FROM efhc_core.alembic_version),"
         "'revisions',(SELECT count(*) FROM efhc_core.alembic_version),"
         "'monthly',to_regclass('efhc_core.economy_monthly_snapshot') IS NOT NULL,"
         "'daily',to_regclass('efhc_core.economy_daily_snapshot') IS NOT NULL,"
         "'credentials',to_regclass('efhc_core.ton_provider_credentials') IS NOT NULL,"
         "'tables',(SELECT count(*) FROM information_schema.tables WHERE table_schema IN "
         "('efhc_core','efhc_admin') AND table_type='BASE TABLE' AND table_name<>'alembic_version'))")
    def capture(args):
        out=subprocess.run(["/usr/bin/docker",*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,check=True,timeout=20,env=COMMAND_ENV,close_fds=True).stdout
        if len(out)>8192:raise ValueError("recovery probe bound")
        return out
    observed=json.loads(capture(["exec",stable["db_container"],"sh","-ceu",
        'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=8000"; exec psql -X -v ON_ERROR_STOP=1 -Atc "$1"',
        "efhc-read",sql]))
    if observed!={"revision":"0001","revisions":1,"monthly":True,"daily":False,"credentials":False,"tables":61}:
        raise ValueError("prior database changed")
    for service in ("db","backend","scheduler","frontend","proxy"):
        ids=capture(["ps","--filter","label=com.docker.compose.project="+stable["project"],
            "--filter","label=com.docker.compose.service="+service,"--format","{{.ID}}"]).decode("ascii").splitlines()
        if len(ids)!=1 or not re.fullmatch(r"[a-f0-9]{12,64}",ids[0]):raise ValueError("old service identity")
        row=json.loads(capture(["inspect","--format","{{json .State}}",ids[0]]))
        if row.get("Running") is not True or (row.get("Health") or {}).get("Status")!="healthy":
            raise ValueError("old writer health")
    return float(record["updated"])
def verify_fresh_backup(stable,cutoff,selected_archive=None):
    import datetime
    directory=release/"backups";safe(directory,True)
    candidates=sorted((x for x in directory.iterdir() if re.fullmatch(
        r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9]+\.tar\.gz\.enc",x.name)),reverse=True)
    if not candidates:raise ValueError("fresh backup missing")
    archive=candidates[0] if selected_archive is None else selected_archive
    if archive not in candidates:raise ValueError("backup candidate pin")
    safe(archive)
    timestamp=datetime.datetime.strptime(archive.name.split("-")[2],"%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()
    if timestamp<int(cutoff) or timestamp>time.time()+5:raise ValueError("fresh backup required")
    sidecar=archive.with_suffix(archive.suffix+".sha256");safe(sidecar)
    if (archive.stat().st_size>512*1024*1024 or sidecar.stat().st_size>256
        or sidecar.read_text("ascii")!=digest(archive)+"  "+archive.name+"\n"):
        raise ValueError("backup checksum")
    key=release/"shared/backup.key";safe(key)
    package="EFHC_Bot_v"+PRIOR_VERSION.replace(".","_")+".zip"
    retained=release/"packages"/package;safe(retained)
    retained_sum=retained.with_suffix(retained.suffix+".sha256");safe(retained_sum)
    expected_package=digest(retained)
    if retained_sum.read_text("ascii")!=expected_package+"  "+package+"\n":
        raise ValueError("prior package checksum")
    with tempfile.TemporaryDirectory(prefix=".verified-current-backup-",dir=root) as name:
        scratch=Path(name);home=scratch/"gnupg";home.mkdir(mode=0o700)
        tar=scratch/"recovery.tar.gz"
        try:
            result=subprocess.run(["/usr/bin/gpg","--no-options","--homedir",str(home),"--batch",
                "--quiet","--pinentry-mode","loopback","--passphrase-file",str(key),"--status-fd","1",
                "--no-symkey-cache","--output",str(tar),"--decrypt",str(archive)],
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                check=True,timeout=45,env=COMMAND_ENV,close_fds=True)
            lines=result.stdout.splitlines()
            if (len(result.stdout)>16384 or b"[GNUPG:] DECRYPTION_OKAY" not in lines
                or b"[GNUPG:] GOODMDC" not in lines
                or not any(x==b"[GNUPG:] DECRYPTION_INFO 2 9" or x.startswith(b"[GNUPG:] DECRYPTION_INFO 2 9 ") for x in lines)):
                raise ValueError("backup authentication")
        finally:
            subprocess.run(["/usr/bin/gpgconf","--homedir",str(home),"--kill","gpg-agent"],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,env=COMMAND_ENV)
        if tar.stat().st_size>512*1024*1024:raise ValueError("backup bound")
        hashes={};small={};total=0
        expected={"MANIFEST.sha256","postgres.dump","release.env",package,package+".sha256"}
        dump=scratch/"postgres.dump"
        with tarfile.open(tar,"r|gz") as stream:
            for member in stream:
                if (not member.isreg() or member.name not in expected or member.name in hashes or member.size<1):
                    raise ValueError("backup member")
                total+=member.size
                if total>512*1024*1024:raise ValueError("backup bound")
                h=hashlib.sha256();src=stream.extractfile(member)
                if src is None:raise ValueError("backup member")
                capture=member.name=="MANIFEST.sha256" or member.name.endswith(".sha256")
                if capture and member.size>4096:raise ValueError("backup manifest bound")
                payload=bytearray()
                if member.name=="postgres.dump":
                    with os.fdopen(os.open(dump,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"wb") as output:
                        while chunk:=src.read(65536):
                            h.update(chunk);output.write(chunk)
                else:
                    while chunk:=src.read(65536):
                        h.update(chunk)
                        if capture:payload.extend(chunk)
                hashes[member.name]=h.hexdigest()
                if capture:small[member.name]=bytes(payload)
        if set(hashes)!=expected:raise ValueError("backup inventory")
        manifest="".join(hashes[k]+"  "+k+"\n" for k in
            ("postgres.dump","release.env",package,package+".sha256")).encode()
        if (small["MANIFEST.sha256"]!=manifest
            or small[package+".sha256"]!=(expected_package+"  "+package+"\n").encode()
            or hashes[package]!=expected_package or hashes[package+".sha256"]!=digest(retained_sum)
            or hashes["release.env"]!=stable["env_sha256"]):
            raise ValueError("backup not exact current release")
        # Child stdin is the OS descriptor, not Python's logical buffered position.
        # Buffered read(5)+seek(0) can retain the buffer and leave raw offset nonzero.
        with dump.open("rb",buffering=0) as source:
            if source.read(5)!=b"PGDMP":raise ValueError("backup dump format")
            source.seek(0)
            if os.lseek(source.fileno(),0,os.SEEK_CUR)!=0:raise ValueError("backup dump offset")
            result=subprocess.run(["/usr/bin/docker","exec","-i",stable["db_container"],"pg_restore","--list"],
                stdin=source,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=False,
                timeout=30,env=COMMAND_ENV,close_fds=True)
            if result.returncode!=0:
                detail=result.stderr[-8192:].lower()
                if any(x in detail for x in (b"magic string",b"valid archive",b"input file is too short",
                                              b"unexpected end",b"could not read from input file",b"end of file")):
                    raise ValueError("backup pg_restore archive input")
                if b"unsupported version" in detail:raise ValueError("backup pg_restore version")
                if b"no such container" in detail:raise ValueError("backup pg_restore container")
                if b"permission denied" in detail:raise ValueError("backup pg_restore permissions")
                raise ValueError("backup pg_restore list failed")
    return True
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
    recovery_evidence(stable)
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
    proof={"db_unchanged":True,**env_preserved(report,stable),"compatible_preflight":True}
    if RECOVERY:
        # The signed update stops writers, creates and verifies this prior
        # generation before MIGRATING; independently confirm it after apply.
        verify_fresh_backup(report,stage_marker.stat().st_mtime)
        proof["fresh_backup_verified"]=True
    return proof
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
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":is_additive(c),"RECOVERY":is_recovery(c),
              "FAILED_OPERATION":FAILED_OPERATION,"FAILED_SOURCE":APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":APPROVED_TARGET["series"],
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
                    proof=json.loads(transport.call(recovery.fixed_command(prefix+POST),b"",180 if is_recovery(c) else 60))
                    legacy={"db_unchanged":True,"env_unchanged":True,"compatible_preflight":True}
                    allowed=(dict(legacy,env_values_preserved=True,ton_master_added=False),
                             dict(legacy,env_unchanged=False,env_values_preserved=True,ton_master_added=True)) if is_additive(c) else (legacy,)
                    if is_recovery(c):allowed=tuple(dict(item,fresh_backup_verified=True) for item in allowed)
                    if proof not in allowed:raise ValueError("preservation")
                    recovery.publish("BRIDGE_RELEASE_UPDATE_POST",proof)
            except Exception:
                print("BRIDGE_RELEASE_UPDATE_UNKNOWN_NO_RETRY",flush=True)
        threading.Thread(target=watch,daemon=True).start()
    except Exception:
        print("BRIDGE_RELEASE_UPDATE_UNKNOWN_NO_RETRY",flush=True)
