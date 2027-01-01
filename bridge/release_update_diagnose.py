"""Exact read-only reconciliation of the explicitly approved signed update."""
import json
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as update

READONLY=update.COMMON+r'''
import contextlib
STATES={"PREPARING","FAILED_BEFORE_COMMIT","ACTIVE_RESTART_FAILED",
        "MIGRATING","COMMITTED","FAILED_AFTER_COMMIT","SUCCESS",
        "ROLLBACK_RUNNING","ROLLBACK_FAILED","ROLLED_BACK"}
SERVICES=("db","migrate","backend","scheduler","frontend","proxy")
HEALTH={"healthy","unhealthy","starting"}
CONTAINERS={"created","running","paused","restarting","removing","exited","dead"}
def run_read(args,timeout=20,source=None):
    result=subprocess.run(args,stdin=source or subprocess.DEVNULL,
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL, timeout=timeout,
        env=COMMAND_ENV,close_fds=True)
    if result.returncode or len(result.stdout)>32768:raise ValueError("probe")
    return result.stdout
def journal():
    safe(state,True);path=state/"state.json";safe(path)
    if path.stat().st_size>4*1024*1024:raise ValueError("journal bound")
    record=json.loads(path.read_bytes())["operations"][NEW_OP]
    if record.get("request")!=NEW_REQUEST:raise ValueError("journal pin")
    status=record.get("status")
    if status not in {"PENDING","RUNNING","FAILED","RECONCILE_REQUIRED","SUCCEEDED"}:
        raise ValueError("journal status")
    code=record.get("error_code","NONE")
    allowed={"NONE","PRECHECK_FAILED","MUTATION_UNCERTAIN","READBACK_UNCERTAIN",
             "MAINTENANCE_LOCK_UNCERTAIN"}
    return {"journal":status,"journal_error":code if code in allowed else "OTHER"}
def active():
    for label,version,source in (("PRIOR",PRIOR_VERSION,PRIOR_SOURCE),
                                 ("TARGET",C["version"],C["source_sha"])):
        try:
            active_is(version,source)
            return label
        except (OSError,ValueError):pass
    return "OTHER"
def phase():
    path=release/"update.state"
    if not path.exists():return "MISSING","UNKNOWN"
    safe(path)
    if path.stat().st_size>1024:return "UNKNOWN","UNKNOWN"
    lines=path.read_text().splitlines()
    if len(lines)!=3 or lines[0] not in STATES:return "UNKNOWN","UNKNOWN"
    pair="TARGET" if lines[1:]==["from="+PRIOR_VERSION,"to="+C["version"]] else "PRIOR" if lines[2]=="to="+PRIOR_VERSION else "OTHER"
    return lines[0],pair
def project_identity():
    path=release/"shared/compose-project";safe(path)
    value=path.read_text("ascii").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}",value):raise ValueError("project")
    return value
def container_view(project):
    status={};db=None
    for svc in SERVICES:
        try:
            ids=run_read(["/usr/bin/docker","ps","-a","--filter","label=com.docker.compose.project="+project,
                "--filter","label=com.docker.compose.service="+svc,"--format","{{.ID}}"]).decode("ascii").splitlines()
            if not ids:
                status[svc]={"state":"missing","health":"none","image":"none"};continue
            if len(ids)!=1 or not re.fullmatch(r"[a-f0-9]{12,64}",ids[0]):
                raise ValueError("ambiguous container")
            data=json.loads(run_read(["/usr/bin/docker","inspect","--format",
                '{"state":{{json .State}},"image":{{json .Config.Image}}}',ids[0]]))
            st=data["state"].get("Status")
            health=(data["state"].get("Health") or {}).get("Status")
            image=data["image"]
            image_kind="target" if image.endswith(":"+C["source_sha"]) else "prior" if image.endswith(":"+PRIOR_SOURCE) else "other"
            status[svc]={"state":st if st in CONTAINERS else "unknown",
                         "health":health if health in HEALTH else "none",
                         "image":image_kind}
            if svc=="db" and st=="running":db=ids[0]
        except Exception:status[svc]={"state":"unknown","health":"none","image":"unknown"}
    return status,db
def database(db):
    if db is None:return {"schema":"UNAVAILABLE"}
    sql=("SELECT json_build_object('revision',(SELECT max(version_num) FROM efhc_core.alembic_version),"
         "'monthly',to_regclass('efhc_core.economy_monthly_snapshot') IS NOT NULL,"
         "'daily',to_regclass('efhc_core.economy_daily_snapshot') IS NOT NULL,"
         "'credentials',to_regclass('efhc_core.ton_provider_credentials') IS NOT NULL,"
         "'tables',(SELECT count(*) FROM information_schema.tables WHERE table_schema IN "
         "('efhc_core','efhc_admin') AND table_type='BASE TABLE' AND table_name<>'alembic_version'))")
    try:
        data=json.loads(run_read(["/usr/bin/docker","exec",db,"sh","-ceu",
           'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB"; exec psql -X -v ON_ERROR_STOP=1 -Atc "$1"',
           "efhc-read",sql]))
        if (data.get("revision")!="0001" or any(type(data.get(k)) is not bool for k in ("monthly","daily","credentials"))
            or type(data.get("tables")) is not int or not 0<=data["tables"]<=1000):
            return {"schema":"OTHER"}
        return {"schema":"CONFIRMED",**data}
    except Exception:return {"schema":"UNAVAILABLE"}
def env_read():
    try:
        proof=read_metadata(stage_marker)
        if proof.get("operation_id")!=NEW_OP:return {"env":"UNKNOWN"}
        env=release/"shared/release.env";safe(env)
        if env.stat().st_size>1024*1024:return {"env":"UNKNOWN"}
        observed=env_proof(env.read_bytes())
        if not observed["ton_master_present"]:
            unchanged=observed["env_sha256"]==proof["env_sha256"]
            return {"env":"UNCHANGED" if unchanged else "CHANGED","master_present":False}
        data=env_preserved(proof,observed)
        return {"env":"MASTER_ADDED" if data["ton_master_added"] else "UNCHANGED","master_present":True}
    except Exception:return {"env":"UNKNOWN"}
def image_exists(kind):
    name=("efhc-backend:" if kind=="backend" else "efhc-frontend:")+C["source_sha"]
    try:run_read(["/usr/bin/docker","image","inspect","--format","{{.Id}}",name]);return True
    except Exception:return False
def backup_check():
    # Read and authenticate only newest bounded generation; no restore or new backup.
    try:
        directory=release/"backups";safe(directory,True)
        candidates=sorted((x for x in directory.iterdir() if re.fullmatch(
            r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9]+\.tar\.gz\.enc",x.name)),reverse=True)
        if not candidates:return "MISSING"
        archive=candidates[0];safe(archive)
        sidecar=archive.with_suffix(archive.suffix+".sha256");safe(sidecar)
        if archive.stat().st_size>512*1024*1024 or sidecar.stat().st_size>256:return "UNAVAILABLE"
        if sidecar.read_text("ascii")!=digest(archive)+"  "+archive.name+"\n":return "CHECKSUM_FAILED"
        key=release/"shared/backup.key";safe(key)
        with tempfile.TemporaryDirectory(prefix=".readonly-recovery-",dir=root) as name:
            scratch=Path(name);home=scratch/"gnupg";home.mkdir(mode=0o700)
            tar=scratch/"recovery.tar.gz"
            try:
                run_read(["/usr/bin/gpg","--no-options","--homedir",str(home),"--batch",
                    "--quiet","--pinentry-mode","loopback","--passphrase-file",str(key),
                    "--no-symkey-cache","--output",str(tar),"--decrypt",str(archive)],45)
            finally:
                subprocess.run(["/usr/bin/gpgconf","--homedir",str(home),"--kill","gpg-agent"],
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,env=COMMAND_ENV)
            if tar.stat().st_size>512*1024*1024:return "UNAVAILABLE"
            hashes={};small={};total=0
            with tarfile.open(tar,"r|gz") as stream:
                for m in stream:
                    if (not m.isreg() or m.name in hashes or len(hashes)>=5 or m.size<1
                        or not (m.name in {"MANIFEST.sha256","postgres.dump","release.env"}
                        or re.fullmatch(r"EFHC_Bot_v[0-9]+_[0-9]+_[0-9]+\.zip(?:\.sha256)?",m.name))):
                        return "MANIFEST_FAILED"
                    total+=m.size
                    if total>512*1024*1024:return "UNAVAILABLE"
                    h=hashlib.sha256();src=stream.extractfile(m)
                    if src is None:return "MANIFEST_FAILED"
                    capture=m.name=="MANIFEST.sha256" or m.name.endswith(".sha256")
                    if capture and m.size>4096:return "MANIFEST_FAILED"
                    payload=bytearray()
                    while chunk:=src.read(65536):
                        h.update(chunk)
                        if capture:payload.extend(chunk)
                    hashes[m.name]=h.hexdigest()
                    if capture:small[m.name]=bytes(payload)
            package="EFHC_Bot_v"+PRIOR_VERSION.replace(".","_")+".zip"
            expected={"MANIFEST.sha256","postgres.dump","release.env",package,package+".sha256"}
            if set(hashes)!=expected:return "OTHER_GENERATION"
            manifest="".join(hashes[k]+"  "+k+"\n" for k in
                ("postgres.dump","release.env",package,package+".sha256")).encode()
            if small["MANIFEST.sha256"]!=manifest or small[package+".sha256"]!=(hashes[package]+"  "+package+"\n").encode():
                return "MANIFEST_FAILED"
            return "AUTHENTICATED_MANIFEST"
    except Exception:return "UNAVAILABLE"
def diagnose():
    try:report=journal()
    except Exception:report={"journal":"UNKNOWN","journal_error":"UNKNOWN"}
    report["active"]=active()
    try:report["phase"],report["phase_pair"]=phase()
    except Exception:report["phase"],report["phase_pair"]="UNKNOWN","UNKNOWN"
    try:report["containers"],db=container_view(project_identity())
    except Exception:
        report["containers"]={svc:{"state":"unknown","health":"none","image":"unknown"} for svc in SERVICES}
        db=None
    report["database"]=database(db)
    report.update(env_read())
    report["target_backend_image"]=image_exists("backend")
    report["target_frontend_image"]=image_exists("frontend")
    report["backup"]=backup_check()
    return report
try:print(json.dumps(diagnose(),separators=(",",":")))
except Exception:print('{"status":"UNKNOWN"}')
'''
def validate(data):
    allowed={"journal","journal_error","active","phase","phase_pair","containers","database","env",
             "master_present","target_backend_image","target_frontend_image","backup"}
    if data=={"status":"UNKNOWN"}:return data
    if not isinstance(data,dict) or set(data)-allowed or not allowed-{"master_present"}<=set(data):
        raise ValueError("response")
    # Strict nested field/type bounds; root gets only known status categories.
    categories={"journal":{"PENDING","RUNNING","FAILED","RECONCILE_REQUIRED","SUCCEEDED","UNKNOWN"},
        "journal_error":{"NONE","PRECHECK_FAILED","MUTATION_UNCERTAIN","READBACK_UNCERTAIN","MAINTENANCE_LOCK_UNCERTAIN","OTHER","UNKNOWN"},
        "active":{"PRIOR","TARGET","OTHER"},"phase":{"PREPARING","FAILED_BEFORE_COMMIT","ACTIVE_RESTART_FAILED","MIGRATING","COMMITTED","FAILED_AFTER_COMMIT","SUCCESS","ROLLBACK_RUNNING","ROLLBACK_FAILED","ROLLED_BACK","MISSING","UNKNOWN"},
        "phase_pair":{"TARGET","PRIOR","OTHER","UNKNOWN"},"env":{"UNCHANGED","CHANGED","MASTER_ADDED","UNKNOWN"},
        "backup":{"MISSING","UNAVAILABLE","CHECKSUM_FAILED","MANIFEST_FAILED","OTHER_GENERATION","AUTHENTICATED_MANIFEST"}}
    for key,values in categories.items():
        if not isinstance(data[key],str) or data[key] not in values:raise ValueError("category")
    if set(data["containers"])!={"db","migrate","backend","scheduler","frontend","proxy"}:raise ValueError("services")
    for row in data["containers"].values():
        if (set(row)!={"state","health","image"} or row["state"] not in {"created","running","paused","restarting","removing","exited","dead","missing","unknown"}
           or row["health"] not in {"healthy","unhealthy","starting","none"} or row["image"] not in {"target","prior","other","none","unknown"}):raise ValueError("service")
    db=data["database"]
    if db.get("schema")=="CONFIRMED":
        if (set(db)!={"schema","revision","monthly","daily","credentials","tables"} or db["revision"]!="0001"
            or any(type(db[k]) is not bool for k in ("monthly","daily","credentials")) or type(db["tables"]) is not int or not 0<=db["tables"]<=1000):raise ValueError("database")
    elif db not in ({"schema":"UNAVAILABLE"},{"schema":"OTHER"}):raise ValueError("database")
    for key in ("master_present","target_backend_image","target_frontend_image"):
        if key in data and type(data[key]) is not bool:raise ValueError("flag")
    return data

def start(control,raw):
    try:
        c,receipt=update.config(raw)
        if not update.is_additive(c):raise ValueError("exact target")
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        data=json.loads(prior.transport_for(control).call(recovery.fixed_command(prefix+READONLY),b"",180))
        recovery.publish("BRIDGE_RELEASE_UPDATE_DIAGNOSE",validate(data))
    except Exception:
        recovery.publish("BRIDGE_RELEASE_UPDATE_DIAGNOSE",{"status":"UNKNOWN"})
