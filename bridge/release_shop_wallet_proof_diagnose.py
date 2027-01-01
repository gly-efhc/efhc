"""Exact OWNER order#1 wallet-linkage diagnostic. No financial writes."""
import hashlib
import json
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_update_next as update
from . import release_update_post_diagnose as post

REMOTE=update.COMMON+post.NATIVE+r'''
SQL="""
BEGIN TRANSACTION READ ONLY;
WITH target AS (
    SELECT global_id, extra->>'payer_wallet_address' AS payer,
           created_at, paid_at
    FROM efhc_core.shop_orders
    WHERE id=1 AND global_id=88 AND status='PAID_AUTO' AND type='EFHC'
)
SELECT json_build_object(
    'paid_target_count',(SELECT count(*) FROM target),
    'payer_present',EXISTS(SELECT 1 FROM target
                          WHERE payer IS NOT NULL AND payer<>''),
    'own_matching_rows',(SELECT count(*) FROM efhc_core.wallet_bindings w
        JOIN target t ON w.global_id=t.global_id AND w.wallet_address=t.payer),
    'own_active_verified',(SELECT count(*) FROM efhc_core.wallet_bindings w
        JOIN target t ON w.global_id=t.global_id AND w.wallet_address=t.payer
        WHERE w.is_active AND w.proof_verified),
    'verified_before_order',(SELECT count(*) FROM efhc_core.wallet_bindings w
        JOIN target t ON w.global_id=t.global_id AND w.wallet_address=t.payer
        WHERE w.proof_verified_at<=t.created_at),
    'verified_before_paid',(SELECT count(*) FROM efhc_core.wallet_bindings w
        JOIN target t ON w.global_id=t.global_id AND w.wallet_address=t.payer
        WHERE w.proof_verified_at<=t.paid_at),
    'other_owner_rows',(SELECT count(*) FROM efhc_core.wallet_bindings w
        JOIN target t ON w.global_id<>t.global_id AND w.wallet_address=t.payer),
    'consumed_proofs',(SELECT count(*) FROM efhc_core.wallet_proof_token_uses u
        JOIN target t ON u.global_id=t.global_id AND u.wallet_address=t.payer),
    'proofs_before_order',(SELECT count(*) FROM efhc_core.wallet_proof_token_uses u
        JOIN target t ON u.global_id=t.global_id AND u.wallet_address=t.payer
        WHERE u.created_at<=t.created_at),
    'connect_records',(SELECT count(*) FROM efhc_core.wallet_connect_idempotency i
        JOIN target t ON i.global_id=t.global_id AND i.wallet_address=t.payer)
);
ROLLBACK;
"""
def db_identity():
    project_file=release/"shared/compose-project"
    safe(project_file)
    project=project_file.read_text("ascii").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}",project):
        raise ValueError("project")
    def docker(args):
        raw=subprocess.run(["/usr/bin/docker",*args],stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,check=True,
            timeout=20,env=COMMAND_ENV,close_fds=True).stdout
        if len(raw)>256:raise ValueError("database identity")
        lines=raw.decode("ascii").splitlines()
        if len(lines)!=1 or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}",lines[0]):
            raise ValueError("database identity")
        return lines[0]
    volume=docker(["volume","ls","--quiet","--filter",
        "label=com.docker.compose.project="+project,"--filter",
        "label=com.docker.compose.volume=efhc_postgres_data"])
    db=docker(["ps","--filter","label=com.docker.compose.project="+project,
        "--filter","label=com.docker.compose.service=db","--format","{{.ID}}"])
    return {"project":project,"db_volume":volume,"db_container":db}
def prove_live(engine):
    j=engine._read_journal()
    row=j["operations"][NEW_OP]
    if not (j["active"] is None and row["request"]==NEW_REQUEST
        and row.get("status")=="SUCCEEDED"
        and row.get("observed_version")==C["version"]
        and row.get("observed_release_sha")==C["source_sha"]
        and row.get("health_ok") is True):
        raise ValueError("native not successful")
    active_is(C["version"],C["source_sha"])
    report=read_metadata(stage_marker)
    if not (report.get("operation_id")==NEW_OP
        and report.get("artifact_sha256")==C["sfx_sha256"]
        and report.get("source_sha")==C["source_sha"]
        and report.get("compatible") is True):
        raise ValueError("stage identity")
    stable=db_identity()
    if any(report[k]!=stable[k] for k in stable):
        raise ValueError("database identity")
    return stable
def read_counts(stable):
    out=subprocess.run(["/usr/bin/docker","exec",stable["db_container"],"sh","-ceu",
        'export PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=8000"; exec psql -X -q -v ON_ERROR_STOP=1 -Atc "$1"',
        "efhc-read",SQL],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        check=True,timeout=20,env=COMMAND_ENV,close_fds=True).stdout
    if not 0<len(out)<=2048:raise ValueError("database response")
    return validate_counts(json.loads(out))
def diagnose():
    try:
        _,engine=validate_install()
        stable=prove_live(engine)
        counts=read_counts(stable)
        if prove_live(engine)!=stable:raise ValueError("database identity")
        return {"status":"READ_OK","counts":counts}
    except Exception:
        return {"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}
'''
# The same response validator runs inside the remote safe script and locally.
COUNT_KEYS={"paid_target_count","own_matching_rows","own_active_verified",
    "verified_before_order","verified_before_paid","other_owner_rows",
    "consumed_proofs","proofs_before_order","connect_records"}
def validate_counts(data):
    if (not isinstance(data,dict) or set(data)!=COUNT_KEYS|{"payer_present"}
            or type(data["payer_present"]) is not bool
            or any(type(data[k]) is not int or not 0<=data[k]<=1000000 for k in COUNT_KEYS)
            or data["paid_target_count"]>1
            or data["own_active_verified"]>data["own_matching_rows"]
            or data["verified_before_order"]>data["own_matching_rows"]
            or data["verified_before_paid"]>data["own_matching_rows"]
            or data["proofs_before_order"]>data["consumed_proofs"]
            or (not data["payer_present"] and any(data[k] for k in COUNT_KEYS-{"paid_target_count"}))
            or (data["paid_target_count"]==0 and data["payer_present"])):
        raise ValueError("categorical response")
    return data

def validate(data):
    if isinstance(data,dict) and data=={"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"}:
        return data
    if not isinstance(data,dict) or set(data)!={"status","counts"} or data["status"]!="READ_OK":
        raise ValueError("response")
    return {"status":"READ_OK","counts":validate_counts(data["counts"])}

def remote_program():
    import inspect
    return (REMOTE+"\nCOUNT_KEYS=set("+repr(sorted(COUNT_KEYS))+")\n"+inspect.getsource(validate_counts)
            +"\nprint(json.dumps(diagnose(),separators=(\",\",\":\")))\n")

def start(control,raw):
    label="BRIDGE_RELEASE_SHOP_WALLET_PROOF_DIAGNOSE"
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
        raw_result=prior.transport_for(control).call(recovery.fixed_command(prefix+remote_program()),b"",120)
        recovery.publish(label,validate(json.loads(raw_result)))
    except Exception:
        recovery.publish(label,{"status":"BLOCKED","reason":"READ_ONLY_PROOF_UNAVAILABLE"})
