"""Fixed 0004 reconciliation using the digest-pinned native worker and its locks."""
import hashlib
import json
import re
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as update
from . import release_recovery_diagnose as diag

PROOF=diag.REMOTE[diag.REMOTE.index("def old_marker_fields"):diag.REMOTE.index("def preflight_readonly")]
REMOTE=update.COMMON+PROOF+r'''
import runpy

def validate_install():
    safe(worker);safe(config);safe(state,True);safe(root,True);safe(marker)
    if digest(worker)!=WORKER_SHA:raise ValueError("native worker pin")
    wanted={"target_id":META["target_id"],"state_dir":str(state),"inbox_dir":str(inbox),
            "release_home":str(release),"verifier":str(bundle/"sfx_verify.py"),
            "keyring":str(bundle/"RELEASE-trusted.gpg"),"fingerprint":FINGERPRINT,
            "install_env_file":str(env_file)}
    if read_metadata(config)!=wanted:raise ValueError("native config pin")
    if marker.read_bytes()!=b"READY\n":raise ValueError("native marker")
    native=runpy.run_path(str(worker),run_name="_efhc_reconcile_native")
    engine=native["Worker"](native["load_config"](config))
    if engine.journal!=state/"state.json" or engine.lock!=state/"state.lock" or engine.execution_lock!=state/"execution.lock":
        raise ValueError("native lock identity")
    return native,engine

def prove(j):
    first=j["operations"][OPERATION]
    prev=j["operations"][PRIOR_OPERATION]
    for row,version,source,action,artifact in (
        (first,VERSION,SOURCE,"install",SFX_SHA),
        (prev,PRIOR_VERSION,PRIOR_SOURCE,"update",PRIOR_ARTIFACT)):
        req=row["request"]
        if not (req.get("action")==action and req.get("release_sha")==source and req.get("artifact_sha256")==artifact
            and row.get("status")=="SUCCEEDED" and row.get("observed_release_sha")==source
            and row.get("observed_version")==version and row.get("health_ok") is True):
            raise ValueError("prior success")
    old=j["operations"][FAILED_OPERATION]
    flags=active_journal_flags(j)
    if not (flags["journal_consistent"] and flags["failed_request_exact"] and flags["new_operation_absent"]
            and old.get("error_code")=="MUTATION_UNCERTAIN"):
        raise ValueError("journal proof")
    if not unit_flags(FAILED_OPERATION)["unit_quiescent"]:raise ValueError("unit not quiescent")
    if os.path.lexists(release/"shared/domain-change.pending"):raise ValueError("pending configuration")
    flags={}
    old_marker=prior_physical_readonly(flags)
    if not (old_marker and all(old_marker.values()) and all(flags.get(k) for k in (
        "prior_active","target_dir_absent","target_package_absent","failed_before_commit",
        "prior_master_absent","prior_db_and_writers_healthy"))):
        raise ValueError("physical proof")
    stable=stable_state()
    latest=old_marker_fields(stable)
    if not latest or not all(latest.values()):raise ValueError("runtime changed")
    if os.path.lexists(stage_marker) or os.path.lexists(inbox/C["sfx_sha256"]):raise ValueError("new target staged")
    sign_dir=Path("/var/lib/efhc-build-artifacts")/C["claim"]/"signing"
    safe(sign_dir,True);archive=sign_dir/"signed.tar.gz";safe(archive)
    if archive.stat().st_size!=C["signed_size"] or digest(archive)!=C["signed_sha256"]:
        raise ValueError("target archive")
    if read_metadata(sign_dir/"verification.json")!=RECEIPT:raise ValueError("target receipt")
    keyring=bundle/"RELEASE-trusted.gpg";safe(keyring)
    if digest(keyring)!=KEYRING_SHA or RECEIPT["keyring_sha256"]!=KEYRING_SHA:raise ValueError("target trust")
    return old,stable

def reconcile(engine,native):
    # Same order as native execution: execution lock then journal lock.
    for path in (engine.lock,engine.execution_lock):safe(path)
    with native["_flock"](engine.execution_lock,nonblocking=True),native["_flock"](engine.lock,nonblocking=True):
        j=engine._read_journal()
        old,stable=prove(j)
        path=root/("update-"+FAILED_SERIES+"-reconciliation.json")
        if old.get("status")=="FAILED" and j["active"] is None:
            receipt=failed_reconciliation_receipt(stable,old)
            if receipt["owner_approval"]!=APPROVAL:raise ValueError("approval mismatch")
            return "ALREADY_RECONCILED"
        if j["active"]!=FAILED_OPERATION or old.get("status")!="RECONCILE_REQUIRED":
            raise ValueError("active operation mismatch")
        expected={"schema":1,"decision":"CONFIRMED_PRECOMMIT_FAILURE","owner_approval":APPROVAL,
                  "prior_version":PRIOR_VERSION,"prior_source":PRIOR_SOURCE,"original_record":old,
                  "next_request":NEW_REQUEST,"stable":stable}
        if os.path.lexists(path):
            if read_metadata(path)!=expected:raise ValueError("existing receipt mismatch")
        else:
            put(path,pure(expected));sync_dir(root)
        # Existing native API performs atomic journal save. Do not rewrite raw JSON.
        engine._transition(j,FAILED_OPERATION,"FAILED",error_code="MUTATION_UNCERTAIN")
        current=engine._read_journal()
        if current["active"] is not None:raise ValueError("journal postcondition")
        failed_reconciliation_receipt(stable,current["operations"][FAILED_OPERATION])
        return "RECONCILED"
def main():
    safe(worker)
    actual=digest(worker)
    if actual!=WORKER_SHA:
        return {"status":"BLOCKED","reason":"WORKER_PIN_MISMATCH","worker_sha256":actual}
    native,engine=validate_install()
    if not APPLY:
        j=engine._read_journal();prove(j)
        old=j["operations"][FAILED_OPERATION]
        if j["active"]!=FAILED_OPERATION or old.get("status")!="RECONCILE_REQUIRED":
            raise ValueError("not active")
        return {"status":"READY_READONLY","reason":"EXACT_NATIVE_PROOF","worker_sha256":actual}
    return {"status":reconcile(engine,native),"reason":"CONFIRMED_PRECOMMIT_FAILURE","worker_sha256":actual}
try:print(json.dumps(main(),separators=(",",":")))
except Exception:print(json.dumps({"status":"BLOCKED","reason":"PROOF_OR_TRANSITION_UNKNOWN_NO_RETRY"},separators=(",",":")))
'''
def start(control,raw,approval="",apply=False):
    try:
        c,receipt=update.config(raw)
        if not update.is_recovery(c):raise ValueError("exact target")
        if apply and not re.fullmatch(r"Sentinel_[0-9a-f]{32}",approval):raise ValueError("owner authorization required")
        # Expected digest from repository-native exact worker source, not self-digest.
        sha=hashlib.sha256(recovery.worker_source().encode()).hexdigest()
        pins={"C":c,"RECEIPT":receipt,"ADDITIVE":True,"RECOVERY":True,
              "PRIOR_VERSION":update.PRIOR_VERSION,"PRIOR_SOURCE":update.PRIOR_SOURCE,
              "PRIOR_ARTIFACT":update.PRIOR_ARTIFACT,"PRIOR_OPERATION":update.PRIOR_OPERATION,
              "FAILED_OPERATION":update.FAILED_OPERATION,"FAILED_SOURCE":update.APPROVED_TARGET["source_sha"],
              "FAILED_ARTIFACT":update.APPROVED_TARGET["sfx_sha256"],"FAILED_SERIES":update.APPROVED_TARGET["series"],
              "WORKER_SHA":sha,"APPLY":apply,"APPROVAL":approval if apply else ""}
        prefix="".join(k+"="+repr(v)+"\n" for k,v in pins.items())
        data=json.loads(prior.transport_for(control).call(recovery.fixed_command(prefix+REMOTE),b"",180))
        allowed={"BLOCKED":{"WORKER_PIN_MISMATCH","PROOF_OR_TRANSITION_UNKNOWN_NO_RETRY"},
                 "READY_READONLY":{"EXACT_NATIVE_PROOF"},"RECONCILED":{"CONFIRMED_PRECOMMIT_FAILURE"},
                 "ALREADY_RECONCILED":{"CONFIRMED_PRECOMMIT_FAILURE"}}
        if (not isinstance(data,dict) or set(data)-{"status","reason","worker_sha256"}
            or data.get("reason") not in allowed.get(data.get("status"),set())
            or ("worker_sha256" in data and not re.fullmatch(r"[0-9a-f]{64}",data["worker_sha256"]))):
            raise ValueError("response")
        recovery.publish("BRIDGE_NATIVE_RECONCILIATION",data)
    except Exception:
        recovery.publish("BRIDGE_NATIVE_RECONCILIATION",{"status":"BLOCKED","reason":"LOCAL_OR_TRANSPORT_UNKNOWN_NO_RETRY"})
