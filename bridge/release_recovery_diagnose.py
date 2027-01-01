"""Exact read-only identification of a failed recovery preflight predicate."""
import json
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as update

REMOTE=update.COMMON+r'''
GUARD_CODES={
    "journal bound":"JOURNAL_BOUND",
    "failed operation not reconciled":"FAILED_JOURNAL_NOT_RECONCILED",
    "failed commit phase":"FAILED_PHASE_CHANGED",
    "prior runtime changed":"PRIOR_RUNTIME_CHANGED",
    "prior credential state":"PRIOR_CREDENTIAL_STATE",
    "target version already retained":"TARGET_ALREADY_RETAINED",
    "recovery probe bound":"PROBE_BOUND",
    "prior database changed":"PRIOR_DATABASE_CHANGED",
    "old service identity":"PRIOR_SERVICE_IDENTITY",
    "old writer health":"PRIOR_SERVICE_HEALTH",
    "unsafe path":"UNSAFE_PATH",
    "metadata bound":"METADATA_BOUND",
    "db identity":"DB_IDENTITY",
    "project":"PROJECT_IDENTITY",
    "invalid independent master":"MASTER_INVALID",
    "duplicate env assignment":"ENV_DUPLICATE",
    "invalid env assignment":"ENV_INVALID",
    "env bound":"ENV_BOUND",
    "env path":"ENV_PATH",
}
def error_code(exc):
    if isinstance(exc,subprocess.CalledProcessError):
        args=exc.cmd
        if isinstance(args,list) and len(args)>1 and args[0]=="/usr/bin/docker":
            return {"exec":"DB_PROBE_FAILED","ps":"CONTAINER_PROBE_FAILED","inspect":"HEALTH_PROBE_FAILED",
                    "volume":"VOLUME_PROBE_FAILED"}.get(args[1],"DOCKER_PROBE_FAILED")
        return "PROCESS_FAILED"
    if isinstance(exc,subprocess.TimeoutExpired):return "TIMEOUT"
    if isinstance(exc,KeyError):return "SHAPE_MISMATCH"
    if isinstance(exc,OSError):return "FILE_UNAVAILABLE"
    if isinstance(exc,ValueError):return GUARD_CODES.get(str(exc),"VALUE_INVALID")
    return "UNKNOWN"
def old_marker_fields(stable):
    try:
        marker=read_metadata(root/("update-"+FAILED_SERIES+"-preflight.json"))
        pins={"operation_id":FAILED_OPERATION,"artifact_sha256":FAILED_ARTIFACT,"source_sha":FAILED_SOURCE,"compatible":True}
        keys=("env_sha256","env_other_sha256","ton_master_present","project","db_volume","db_container")
        result={k:marker.get(k)==stable.get(k) for k in keys}
        result["pins"]=all(marker.get(k)==v for k,v in pins.items())
        result["fields"]=set(marker)==set(pins)|set(stable)
        return result
    except Exception:return {}

def active_journal_flags(j):
    active=j.get("active")
    statuses={"PENDING","RUNNING","RECONCILE_REQUIRED"}
    records=j["operations"]
    row=records.get(active,{})
    valid_id=isinstance(active,str) and re.fullmatch(r"[0-9a-f]{32}",active) is not None
    active_rows=[k for k,v in records.items() if v.get("status") in statuses]
    result={
        "active_failed":active==FAILED_OPERATION,
        "active_new":active==NEW_OP,
        "active_other":valid_id and active not in {FAILED_OPERATION,NEW_OP},
        "active_pending":row.get("status")=="PENDING",
        "active_running":row.get("status")=="RUNNING",
        "active_reconcile_required":row.get("status")=="RECONCILE_REQUIRED",
        "active_mutation_uncertain":row.get("error_code")=="MUTATION_UNCERTAIN",
        "journal_consistent":set(j)=={"schema","active","operations"} and j["schema"]==1 and
            active_rows==([] if active is None else [active]),
        "active_timeout_elapsed":False,
        "failed_request_exact":records.get(FAILED_OPERATION,{}).get("request")=={
            "operation_id":FAILED_OPERATION,"target_id":META["target_id"],"action":"update",
            "release_sha":FAILED_SOURCE,"artifact_sha256":FAILED_ARTIFACT},
        "new_operation_absent":NEW_OP not in records,
    }
    age=time.time()-row.get("updated",time.time()) if type(row.get("updated")) in (int,float) else -1
    result["active_timeout_elapsed"]=(age>=180 and result["active_pending"]) or (age>=9000 and result["active_running"])
    return {k:bool(v) for k,v in result.items()}

def unit_flags(active):
    if not isinstance(active,str) or not re.fullmatch(r"[0-9a-f]{32}",active):
        return {"unit_known":False,"unit_quiescent":False}
    try:
        r=subprocess.run(["/usr/bin/systemctl","show","--property=LoadState,ActiveState,SubState",
            "efhc-bridge-"+active+".service"],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,timeout=15,env=COMMAND_ENV,close_fds=True)
        if len(r.stdout)>2048:raise ValueError("unit bound")
        fields=dict(x.split("=",1) for x in r.stdout.decode("ascii").splitlines() if "=" in x)
        known=set(fields)=={"LoadState","ActiveState","SubState"}
        return {"unit_known":known,"unit_quiescent":known and fields["ActiveState"] in {"inactive","failed"}
            and fields["SubState"] in {"dead","failed"} and fields["LoadState"] in {"loaded","not-found"}}
    except Exception:return {"unit_known":False,"unit_quiescent":False}

def prior_physical_readonly(flags):
    active_is(ACTIVE_VERSION,ACTIVE_SOURCE)
    flags["prior_active"]=True
    stable=stable_state()
    marker=old_marker_fields(stable)
    flags["target_dir_absent"]=not os.path.lexists(release/"releases"/C["version"])
    pack=release/"packages"/("EFHC_Bot_v"+C["version"].replace(".","_")+".zip")
    flags["target_package_absent"]=not os.path.lexists(pack) and not os.path.lexists(Path(str(pack)+".sha256"))
    update_state=release/"update.state";safe(update_state)
    flags["failed_before_commit"]=update_state.stat().st_size<=1024 and update_state.read_text().splitlines()==[
        "FAILED_BEFORE_COMMIT","from="+PRIOR_VERSION,"to="+C["version"]]
    flags["prior_master_absent"]=stable.get("ton_master_present") is False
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
    flags["prior_db_and_writers_healthy"]=True
    return marker

def preflight_readonly():
    step="JOURNAL";flags={}
    try:
        path=state/"state.json";safe(path)
        if path.stat().st_size>4*1024*1024:raise ValueError("journal bound")
        j=json.loads(path.read_bytes())
        first=j["operations"][OPERATION]
        prev=j["operations"][PRIOR_OPERATION]
        def success(row,version,source,action,artifact):
            req=row["request"]
            return (req.get("action")==action and req.get("release_sha")==source and req.get("artifact_sha256")==artifact
                and row.get("status")=="SUCCEEDED" and row.get("observed_release_sha")==source
                and row.get("observed_version")==version and row.get("health_ok") is True)
        flags["initial"]=success(first,VERSION,SOURCE,"install",SFX_SHA)
        flags["prior"]=success(prev,PRIOR_VERSION,PRIOR_SOURCE,"update",PRIOR_ARTIFACT)
        flags["journal_idle"]=j.get("active") is None
        if not flags["initial"] or not flags["prior"] or not flags["journal_idle"]:
            flags.update(active_journal_flags(j))
            flags.update(unit_flags(j.get("active")))
            marker={}
            if flags["initial"] and flags["prior"]:
                try:marker=prior_physical_readonly(flags)
                except Exception:flags["prior_db_and_writers_healthy"]=False
            return {"status":"BLOCKED","step":step,"reason":"PRIOR_JOURNAL","flags":flags,"marker":marker}
        step="ACTIVE";active_is(ACTIVE_VERSION,ACTIVE_SOURCE)
        flags["prior_active"]=True
        if os.path.lexists(release/"shared/domain-change.pending"):
            return {"status":"BLOCKED","step":step,"reason":"DOMAIN_PENDING","flags":flags,"marker":{}}
        step="RUNTIME";stable=stable_state()
        marker=old_marker_fields(stable)
        flags["target_dir_absent"]=not os.path.lexists(release/"releases"/C["version"])
        pack=release/"packages"/("EFHC_Bot_v"+C["version"].replace(".","_")+".zip")
        flags["target_package_absent"]=not os.path.lexists(pack) and not os.path.lexists(Path(str(pack)+".sha256"))
        step="RECOVERY_GUARD"
        recovery_evidence(stable)
        flags["recovery_guard"]=True
        step="SIGNED_ARCHIVE"
        sign_dir=Path("/var/lib/efhc-build-artifacts")/C["claim"]/"signing"
        safe(sign_dir,True);archive=sign_dir/"signed.tar.gz";safe(archive)
        flags["archive_pin"]=archive.stat().st_size==C["signed_size"] and digest(archive)==C["signed_sha256"]
        flags["receipt_pin"]=read_metadata(sign_dir/"verification.json")==RECEIPT
        if not flags["archive_pin"] or not flags["receipt_pin"]:
            return {"status":"BLOCKED","step":step,"reason":"SIGNED_PIN","flags":flags,"marker":marker}
        keyring=bundle/"RELEASE-trusted.gpg";safe(keyring)
        flags["keyring_pin"]=digest(keyring)==KEYRING_SHA and RECEIPT["keyring_sha256"]==KEYRING_SHA
        if not flags["keyring_pin"]:return {"status":"BLOCKED","step":step,"reason":"KEYRING_PIN","flags":flags,"marker":marker}
        step="STAGING";safe(inbox,True)
        destination=inbox/C["sfx_sha256"]
        flags["stage_marker_present"]=os.path.lexists(stage_marker)
        flags["destination_present"]=os.path.lexists(destination)
        if flags["stage_marker_present"]:
            data=read_metadata(stage_marker)
            if data!={"operation_id":NEW_OP,"artifact_sha256":C["sfx_sha256"],"source_sha":C["source_sha"],"compatible":True,**stable}:
                return {"status":"BLOCKED","step":step,"reason":"NEW_STAGE_CHANGED","flags":flags,"marker":marker}
            check_files(destination)
            return {"status":"PASS","step":step,"reason":"ALREADY_STAGED","flags":flags,"marker":marker}
        if flags["destination_present"]:
            return {"status":"BLOCKED","step":step,"reason":"PARTIAL_STAGE","flags":flags,"marker":marker}
        step="SIGNED_COMPATIBILITY"
        # No persistent inbox/operation state. Only authenticated candidate
        # check in private transient storage; never invoke apply or submit.
        with tempfile.TemporaryDirectory(prefix=".readonly-preflight-",dir=root) as name:
            directory=Path(name);candidate=directory/"candidate";candidate.mkdir(mode=0o700)
            name="SFX_EFHC_"+C["series"]+".run";wanted={name,name+".sig",name+".sha256"}
            zip_name="EFHC_Bot_v"+C["version"].replace(".","_")+".zip"
            allow=wanted|{zip_name+".sha256","SFX_MANIFEST.json","PACKAGING_EVIDENCE.json",
                "SOURCE_PROVENANCE.json","sfx_verify.py","RELEASE-trusted.gpg","RELEASE-fingerprint.txt","SIGNING_EVIDENCE.json"}
            seen=set()
            with tarfile.open(archive,"r|gz") as tar:
                for m in tar:
                    if m.name not in allow or m.name in seen or not m.isfile() or not 0<m.size<=128*1024*1024:
                        raise ValueError("archive member")
                    seen.add(m.name)
                    if m.name not in wanted:continue
                    if m.size>(C["sfx_bytes"] if m.name==name else 1024*1024):raise ValueError("member size")
                    src=tar.extractfile(m)
                    if src is None:raise ValueError("member")
                    with os.fdopen(os.open(candidate/m.name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),"wb") as out:
                        shutil.copyfileobj(src,out,65536)
            if seen!=allow:raise ValueError("archive incomplete")
            check_files(candidate)
            updater=release/"bin/efhc-update"
            if not updater.is_symlink() or updater.resolve(strict=True)!=release/"releases"/ACTIVE_VERSION/"scripts/release/efhc-update":
                raise ValueError("updater")
            result=subprocess.run([str(updater),"check","--from",str(candidate/name),"--checksum",str(candidate/(name+".sha256")),
                "--signature",str(candidate/(name+".sig")),"--keyring",str(keyring),"--fingerprint",FINGERPRINT],
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120,env=COMMAND_ENV,close_fds=True)
            output=(result.stdout+result.stderr)[-32768:].decode("utf-8","replace")
            flags["compatible"]=result.returncode==0 and ("COMPATIBLE: "+ACTIVE_VERSION+" -> "+C["version"]+".") in output
            if not flags["compatible"]:
                known=(("migration files changed","FROZEN_MIGRATION_MISMATCH"),("Compose topology changed","COMPOSE_TOPOLOGY_MISMATCH"),
                       ("signature","SIGNATURE_CHECK_FAILED"),("Незавершённая операция","PENDING_OPERATION"))
                reason=next((code for needle,code in known if needle.casefold() in output.casefold()),"CANONICAL_CHECK_BLOCKED")
                return {"status":"BLOCKED","step":step,"reason":reason,"flags":flags,"marker":marker}
        return {"status":"PASS","step":step,"reason":"READONLY_COMPATIBLE","flags":flags,"marker":marker}
    except Exception as exc:
        return {"status":"BLOCKED","step":step,"reason":error_code(exc),"flags":flags,"marker":locals().get("marker",{})}
print(json.dumps(preflight_readonly(),separators=(",",":")))
'''
STEPS={"JOURNAL","ACTIVE","RUNTIME","RECOVERY_GUARD","SIGNED_ARCHIVE","STAGING","SIGNED_COMPATIBILITY"}
REASONS={"JOURNAL_BOUND","FAILED_JOURNAL_NOT_RECONCILED","FAILED_PHASE_CHANGED","PRIOR_RUNTIME_CHANGED",
         "PRIOR_CREDENTIAL_STATE","TARGET_ALREADY_RETAINED","PROBE_BOUND","PRIOR_DATABASE_CHANGED","PRIOR_SERVICE_IDENTITY",
         "PRIOR_SERVICE_HEALTH","UNSAFE_PATH","METADATA_BOUND","DB_IDENTITY","PROJECT_IDENTITY","MASTER_INVALID","ENV_DUPLICATE",
         "ENV_INVALID","ENV_BOUND","ENV_PATH","DB_PROBE_FAILED","CONTAINER_PROBE_FAILED","HEALTH_PROBE_FAILED","VOLUME_PROBE_FAILED",
         "DOCKER_PROBE_FAILED","PROCESS_FAILED","TIMEOUT","SHAPE_MISMATCH","FILE_UNAVAILABLE","VALUE_INVALID","UNKNOWN",
         "PRIOR_JOURNAL","DOMAIN_PENDING","SIGNED_PIN","KEYRING_PIN","NEW_STAGE_CHANGED","PARTIAL_STAGE","ALREADY_STAGED",
         "FROZEN_MIGRATION_MISMATCH","COMPOSE_TOPOLOGY_MISMATCH","SIGNATURE_CHECK_FAILED","PENDING_OPERATION",
         "CANONICAL_CHECK_BLOCKED","READONLY_COMPATIBLE"}
FLAGS={"initial","prior","journal_idle","prior_active","target_dir_absent","target_package_absent",
       "recovery_guard","archive_pin","receipt_pin","keyring_pin","stage_marker_present","destination_present","compatible",
       "active_failed","active_new","active_other","active_pending","active_running","active_reconcile_required",
       "active_mutation_uncertain","journal_consistent","active_timeout_elapsed","failed_request_exact","new_operation_absent",
       "unit_known","unit_quiescent","failed_before_commit","prior_master_absent","prior_db_and_writers_healthy"}
MARKER={"env_sha256","env_other_sha256","ton_master_present","project","db_volume","db_container","pins","fields"}
def validate(data):
    if (not isinstance(data,dict) or set(data)!={"status","step","reason","flags","marker"}
        or data["status"] not in {"PASS","BLOCKED"} or data["step"] not in STEPS or data["reason"] not in REASONS):
        raise ValueError("response")
    for key,allowed in (("flags",FLAGS),("marker",MARKER)):
        val=data[key]
        if not isinstance(val,dict) or set(val)-allowed or any(type(x) is not bool for x in val.values()):raise ValueError("flags")
    return data
def start(control,raw):
    try:
        c,receipt=update.config(raw)
        if not update.is_recovery(c):raise ValueError("exact target")
    except Exception:
        recovery.publish("BRIDGE_RECOVERY_PREFLIGHT_DIAGNOSE",{"status":"LOCAL_CONFIG_REJECTED"})
        return
    try:
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
              "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":update.APPROVED_TARGET["series"]}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        data=json.loads(prior.transport_for(control).call(recovery.fixed_command(prefix+REMOTE),b"",180))
        recovery.publish("BRIDGE_RECOVERY_PREFLIGHT_DIAGNOSE",validate(data))
    except Exception:
        recovery.publish("BRIDGE_RECOVERY_PREFLIGHT_DIAGNOSE",{"status":"TRANSPORT_OR_RESPONSE_UNKNOWN"})
