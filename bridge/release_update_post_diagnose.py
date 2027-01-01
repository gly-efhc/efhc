"""Read-only exact 0005 post proof, bounded categorical diagnostics."""
import hashlib
import json
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as update
from . import release_native_reconcile as native

NATIVE= native.REMOTE[native.REMOTE.index("import runpy"):native.REMOTE.index("def prove(j):")]
REMOTE=update.COMMON+NATIVE+r'''
CODES={
    "native worker pin":"WORKER_PIN","native config pin":"WORKER_CONFIG",
    "native marker":"WORKER_MARKER","native lock identity":"WORKER_LOCK",
    "active version":"ACTIVE_VERSION","active source":"ACTIVE_SOURCE","current":"ACTIVE_LINK",
    "unsafe path":"UNSAFE_PATH","metadata bound":"METADATA_BOUND","project":"PROJECT_IDENTITY",
    "db identity":"DB_IDENTITY","env path":"ENV_PATH","env bound":"ENV_BOUND",
    "duplicate env assignment":"ENV_DUPLICATE","invalid env assignment":"ENV_INVALID",
    "invalid independent master":"MASTER_INVALID","env changed":"ENV_CHANGED",
    "existing master changed":"MASTER_CHANGED","master not generated":"MASTER_MISSING",
    "fresh backup missing":"BACKUP_MISSING","fresh backup required":"BACKUP_NOT_FRESH",
    "backup checksum":"BACKUP_CHECKSUM","prior package checksum":"PRIOR_PACKAGE_CHECKSUM",
    "backup authentication":"BACKUP_AUTHENTICATION","backup bound":"BACKUP_BOUND",
    "backup member":"BACKUP_MEMBER","backup manifest bound":"BACKUP_MANIFEST_BOUND",
    "backup inventory":"BACKUP_INVENTORY","backup not exact current release":"BACKUP_OTHER_GENERATION_OR_ENV",
    "backup dump format":"BACKUP_DUMP_FORMAT","backup candidate pin":"BACKUP_CANDIDATE_PIN",
    "backup dump offset":"BACKUP_DUMP_OFFSET","backup pg_restore archive input":"BACKUP_RESTORE_ARCHIVE_INPUT",
    "backup pg_restore version":"BACKUP_RESTORE_VERSION","backup pg_restore container":"BACKUP_RESTORE_CONTAINER",
    "backup pg_restore permissions":"BACKUP_RESTORE_PERMISSIONS","backup pg_restore list failed":"BACKUP_RESTORE_LIST_FAILED",
    "reconciliation receipt shape":"RECONCILIATION_RECEIPT","reconciliation receipt mismatch":"RECONCILIATION_RECEIPT",
}
def reason(exc):
    if isinstance(exc,subprocess.CalledProcessError):
        args=exc.cmd
        if isinstance(args,list) and args:
            return {"/usr/bin/gpg":"BACKUP_DECRYPT_FAILED","/usr/bin/gpgconf":"GPG_AGENT_FAILED",
                    "/usr/bin/docker":"DB_COMMAND_FAILED"}.get(args[0],"PROCESS_FAILED")
        return "PROCESS_FAILED"
    if isinstance(exc,subprocess.TimeoutExpired):return "TIMEOUT"
    if isinstance(exc,FileNotFoundError):return "FILE_MISSING"
    if isinstance(exc,OSError):return "FILE_UNAVAILABLE"
    if isinstance(exc,KeyError):return "SHAPE_MISMATCH"
    if isinstance(exc,ValueError):return CODES.get(str(exc),"VALUE_INVALID")
    return "UNKNOWN"
def database(stable):
    sql=("SELECT json_build_object('revision',(SELECT max(version_num) FROM efhc_core.alembic_version),"
         "'revisions',(SELECT count(*) FROM efhc_core.alembic_version),"
         "'monthly',to_regclass('efhc_core.economy_monthly_snapshot') IS NOT NULL,"
         "'daily',to_regclass('efhc_core.economy_daily_snapshot') IS NOT NULL,"
         "'credentials',to_regclass('efhc_core.ton_provider_credentials') IS NOT NULL,"
         "'tables',(SELECT count(*) FROM information_schema.tables WHERE table_schema IN "
         "('efhc_core','efhc_admin') AND table_type='BASE TABLE' AND table_name<>'alembic_version'))")
    out=subprocess.run(["/usr/bin/docker","exec",stable["db_container"],"sh","-ceu",
        'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=8000"; exec psql -X -v ON_ERROR_STOP=1 -Atc "$1"',
        "efhc-read",sql],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        check=True,timeout=20,env=COMMAND_ENV,close_fds=True).stdout
    if len(out)>8192:raise ValueError("db identity")
    data=json.loads(out)
    return data=={"revision":"0001","revisions":1,"monthly":True,"daily":True,"credentials":True,"tables":63}
def fresh_candidates(cutoff):
    import datetime
    directory=release/"backups";safe(directory,True)
    names=sorted((x for x in directory.iterdir() if re.fullmatch(
        r"efhc-recovery-[0-9]{8}T[0-9]{6}Z-[A-Za-z0-9]+\.tar\.gz\.enc",x.name)),reverse=True)
    if len(names)>10:raise ValueError("backup bound")
    return [x for x in names if int(cutoff)<=datetime.datetime.strptime(x.name.split("-")[2],
            "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()<=time.time()+5]
def backup_result(report,stable,cutoff):
    # Verify retained prior package/ENV digest, not a later target generation.
    candidates=fresh_candidates(cutoff)
    if not candidates:return False,"BACKUP_NOT_FRESH",0
    last="BACKUP_MISSING"
    # Time bound: canonical verification max85s each. At most two candidates
    # per request (newest plus predecessor), normally one fresh precommit.
    # More than two requires separate explicit audit, never declare PASS.
    if len(candidates)>2:return False,"BACKUP_SCAN_BOUND",len(candidates)
    for archive in candidates:
        try:
            if verify_fresh_backup({**report,"db_container":stable["db_container"]},cutoff,archive):
                return True,"PASS",len(candidates)
        except Exception as exc:last=reason(exc)
    return False,last,len(candidates)
def diagnose():
    step="JOURNAL";flags={};errors={}
    try:
        _,engine=validate_install()
        j=engine._read_journal();row=j["operations"][NEW_OP]
        flags["native_succeeded"]=(row["request"]==NEW_REQUEST and row.get("status")=="SUCCEEDED"
            and row.get("observed_version")==C["version"] and row.get("observed_release_sha")==C["source_sha"]
            and row.get("health_ok") is True)
        flags["journal_idle"]=j["active"] is None
        if not flags["native_succeeded"] or not flags["journal_idle"]:
            return {"status":"BLOCKED","step":step,"flags":flags,"errors":{"journal":"NATIVE_NOT_SUCCESS"},"fresh_candidates":0}
        step="STAGE";report=read_metadata(stage_marker)
        flags["preflight_pin"]=(report.get("operation_id")==NEW_OP and report.get("artifact_sha256")==C["sfx_sha256"]
            and report.get("source_sha")==C["source_sha"] and report.get("compatible") is True)
        if not flags["preflight_pin"]:
            return {"status":"BLOCKED","step":step,"flags":flags,"errors":{"stage":"PREFLIGHT_PIN"},"fresh_candidates":0}
        original={k:v for k,v in report.items() if k not in {"operation_id","artifact_sha256","source_sha","compatible"}}
        failed_reconciliation_receipt(original,j["operations"][FAILED_OPERATION]);flags["prior_reconciled"]=True
        step="ACTIVE";active_is(C["version"],C["source_sha"]);flags["active_exact"]=True
        state_path=release/"update.state";safe(state_path)
        flags["update_success"]=state_path.stat().st_size<=1024 and state_path.read_text().splitlines()==[
            "SUCCESS","from="+PRIOR_VERSION,"to="+C["version"]]
        step="RUNTIME";stable=stable_state()
        for k in ("project","db_volume","db_container"):
            flags[k+"_unchanged"]=report[k]==stable[k]
        flags["master_present"]=stable["ton_master_present"] is True
        flags["master_added"]=report["ton_master_present"] is False and flags["master_present"]
        flags["env_other_unchanged"]=report["env_other_sha256"]==stable["env_other_sha256"]
        try:
            proof=env_preserved(report,stable)
            flags["env_preserved"]=proof["env_values_preserved"] is True
        except Exception as exc:
            flags["env_preserved"]=False;errors["env"]=reason(exc)
        try:flags["schema_exact"]=database(stable)
        except Exception as exc:
            flags["schema_exact"]=False;errors["schema"]=reason(exc)
        step="BACKUP"
        fresh=0
        try:
            if not flags["project_unchanged"] or not flags["db_volume_unchanged"]:
                raise ValueError("db identity")
            ok,why,fresh=backup_result(report,stable,stage_marker.stat().st_mtime)
            flags["fresh_backup_verified"]=ok
            if not ok:errors["backup"]=why
        except Exception as exc:
            flags["fresh_backup_verified"]=False;errors["backup"]=reason(exc)
        required=("native_succeeded","journal_idle","preflight_pin","prior_reconciled","active_exact","update_success",
                  "project_unchanged","db_volume_unchanged","db_container_unchanged","master_present",
                  "env_other_unchanged","env_preserved","schema_exact","fresh_backup_verified","master_added")
        ok=all(flags.get(k) is True for k in required)
        return {"status":"PASS" if ok else "BLOCKED","step":"COMPLETE","flags":flags,"errors":errors,"fresh_candidates":fresh}
    except Exception as exc:
        errors["fatal"]=reason(exc)
        return {"status":"BLOCKED","step":step,"flags":flags,"errors":errors,"fresh_candidates":0}
print(json.dumps(diagnose(),separators=(",",":")))
'''
FLAGS={"native_succeeded","journal_idle","preflight_pin","prior_reconciled","active_exact","update_success",
       "project_unchanged","db_volume_unchanged","db_container_unchanged","master_present","master_added",
       "env_other_unchanged","env_preserved","schema_exact","fresh_backup_verified"}
STEPS={"JOURNAL","STAGE","ACTIVE","RUNTIME","BACKUP","COMPLETE"}
ERRORS={"journal","stage","env","schema","backup","fatal"}
CODES={"WORKER_PIN","WORKER_CONFIG","WORKER_MARKER","WORKER_LOCK","ACTIVE_VERSION","ACTIVE_SOURCE","ACTIVE_LINK",
       "UNSAFE_PATH","METADATA_BOUND","PROJECT_IDENTITY","DB_IDENTITY","ENV_PATH","ENV_BOUND","ENV_DUPLICATE","ENV_INVALID",
       "MASTER_INVALID","ENV_CHANGED","MASTER_CHANGED","MASTER_MISSING","BACKUP_MISSING","BACKUP_NOT_FRESH","BACKUP_CHECKSUM",
       "PRIOR_PACKAGE_CHECKSUM","BACKUP_AUTHENTICATION","BACKUP_BOUND","BACKUP_MEMBER","BACKUP_MANIFEST_BOUND",
       "BACKUP_INVENTORY","BACKUP_OTHER_GENERATION_OR_ENV","BACKUP_DUMP_FORMAT","BACKUP_CANDIDATE_PIN","BACKUP_SCAN_BOUND",
       "BACKUP_DUMP_OFFSET","BACKUP_RESTORE_ARCHIVE_INPUT","BACKUP_RESTORE_VERSION","BACKUP_RESTORE_CONTAINER",
       "BACKUP_RESTORE_PERMISSIONS","BACKUP_RESTORE_LIST_FAILED",
       "RECONCILIATION_RECEIPT","BACKUP_DECRYPT_FAILED","GPG_AGENT_FAILED","DB_COMMAND_FAILED","PROCESS_FAILED","TIMEOUT",
       "FILE_MISSING","FILE_UNAVAILABLE","SHAPE_MISMATCH","VALUE_INVALID","UNKNOWN","NATIVE_NOT_SUCCESS","PREFLIGHT_PIN"}
def validate(data):
    if (not isinstance(data,dict) or set(data)!={"status","step","flags","errors","fresh_candidates"}
        or data["status"] not in {"PASS","BLOCKED"} or data["step"] not in STEPS
        or not isinstance(data["flags"],dict) or set(data["flags"])-FLAGS
        or any(type(x) is not bool for x in data["flags"].values())
        or not isinstance(data["errors"],dict) or set(data["errors"])-ERRORS
        or any(x not in CODES for x in data["errors"].values())
        or type(data["fresh_candidates"]) is not int or not 0<=data["fresh_candidates"]<=10):
        raise ValueError("response")
    if data["status"]=="PASS" and (data["step"]!="COMPLETE" or set(data["flags"])!=FLAGS
            or not all(data["flags"].values()) or data["errors"] or data["fresh_candidates"]<1):
        raise ValueError("incomplete pass proof")
    return data
def start(control,raw):
    try:
        c,receipt=update.config(raw)
        if not update.is_recovery(c):raise ValueError("exact target")
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
              "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":update.APPROVED_TARGET["series"],
              "WORKER_SHA":hashlib.sha256(recovery.worker_source().encode()).hexdigest()}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        result=json.loads(prior.transport_for(control).call(recovery.fixed_command(prefix+REMOTE),b"",240))
        recovery.publish("BRIDGE_RELEASE_UPDATE_POST_DIAGNOSE",validate(result))
    except Exception:
        recovery.publish("BRIDGE_RELEASE_UPDATE_POST_DIAGNOSE",{"status":"BLOCKED","reason":"LOCAL_OR_TRANSPORT_UNKNOWN"})
