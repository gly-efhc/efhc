"""OWNER-approved, bounded repair of RELEASE 1.0.0 auth configuration only."""
import json
import threading
import time
from . import release_apply as prior
from . import release_apply_recovery as recovery

POLICY = r'''
import json, os, re, stat, sys
from pathlib import Path
mode=sys.argv[1]
if mode=="stage":
    src,dst=map(Path,sys.argv[2:4])
    s=src.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or stat.S_IMODE(s.st_mode)!=0o600 or s.st_size>1048576:
        raise ValueError("unsafe env")
    raw=src.read_bytes()
    lines=raw.splitlines(keepends=True)
    matches=[i for i,l in enumerate(lines) if re.match(rb"^[ \t]*(?:#[ \t]*)?AUTH_PROVIDER_FLAGS[ \t]*=",l)]
    if len(matches)!=1: raise ValueError("ambiguous flags")
    i=matches[0]
    line=lines[i]
    if line.rstrip(b"\r\n")!=b"# AUTH_PROVIDER_FLAGS={}  # code default; preserve confirmed profile bindings":
        raise ValueError("unexpected auth config; preserve")
    ending=b"\r\n" if line.endswith(b"\r\n") else (b"\n" if line.endswith(b"\n") else b"")
    lines[i]=b"AUTH_PROVIDER_FLAGS='{\"telegram\":true,\"ton\":true}'"+ending
    if sum(a!=b for a,b in zip(raw.splitlines(keepends=True),lines))!=1:
        raise ValueError("unexpected diff")
    fd=os.open(dst,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(b"".join(lines));f.flush();os.fsync(f.fileno())
elif mode=="compare":
    before,after=(json.loads(Path(p).read_bytes()) for p in sys.argv[2:4])
    for name in ("backend","scheduler","migrate"):
        env=before["services"][name]["environment"]
        if "AUTH_PROVIDER_FLAGS" in env: raise ValueError("unexpected existing flag")
        env["AUTH_PROVIDER_FLAGS"]='{"telegram":true,"ton":true}'
    if before!=after: raise ValueError("unrelated compose change")
else: raise ValueError("mode")
'''

PROBE = r'''
import json,sys
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError
from app.core.config_core import get_settings
flags=get_settings().AUTH_PROVIDER_FLAGS
try:
    req=Request("http://127.0.0.1:8000/api/auth/telegram/session",data=b"{}",headers={"Content-Type":"application/json","X-Telegram-Init-Data":"efhc_invalid_probe"})
    with build_opener(ProxyHandler({})).open(req,timeout=10) as r:
        code=r.status; body=None
except HTTPError as e:
    code=e.code
    body=json.loads(e.read(8193))
def contains(x,want):
    if isinstance(x,dict): return any(contains(v,want) for v in x.values())
    if isinstance(x,list): return any(contains(v,want) for v in x)
    return x==want
if sys.argv[1]=="before":
    ok=flags=={} and code==503 and contains(body,"auth.provider_disabled")
else:
    ok=(flags=={"telegram":True,"ton":True} and code==401
        and contains(body,"auth.telegram_init_data_invalid"))
sys.exit(0 if ok else 1)
'''

SHELL = r'''
set -euo pipefail
umask 077
script_dir=/opt/efhc/current/scripts/release
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
prepare_release_home
active_release
[[ "$active_identity" == "$1" && "$active_version" == "$2" ]] || exit 1
use_project existing
use_managed_env
managed_env="$EFHC_ENV_FILE"
check_private_file "$managed_env"
root="$active"
cd -- "$root"
release_config "$active_identity"
pending="$release_home/shared/domain-change.pending"
[[ ! -e "$pending" && ! -L "$pending" ]] || exit 1
if [[ -f "$release_home/update.state" ]]; then
  case "$(head -n 1 -- "$release_home/update.state")" in
    SUCCESS|FAILED_BEFORE_COMMIT|ROLLED_BACK) ;;
    *) exit 1 ;;
  esac
fi
# The probe string is kept separate from function positional arguments.
probe_code="$4"
probe() { "${compose[@]}" exec -T backend python -c "$probe_code" "$1"; }
if probe after; then printf 'ALREADY_ENABLED\n'; exit 0; fi
probe before || { printf 'PRECONDITION_UNPROVEN\n'; exit 0; }
printf 'DISABLED_CONFIRMED\n'
scratch="$(mktemp -d "$release_home/shared/.auth-flags.XXXXXXXX")"
applying=false
restart_runtime() {
  "${compose[@]}" up --detach --no-deps --force-recreate --no-build --wait --wait-timeout 240 backend scheduler || return
  verify_runtime && verify_https
}
cleanup() {
  local result=$?
  trap - EXIT
  if "$applying"; then
    if mv -T -- "$scratch/previous.env" "$managed_env" && (
      export EFHC_ENV_FILE="$managed_env"
      release_config "$active_identity" && restart_runtime
    ); then
      rm -f -- "$pending"
      printf 'ROLLED_BACK\n'
    else
      printf 'ROLLBACK_NEEDS_ATTENTION\n'
      exit 1
    fi
  fi
  rm -rf -- "$scratch"
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
db_before="$(database_volumes)"
[[ -n "$db_before" && "$db_before" != *$'\n'* ]] || exit 1
db_id_before="$("${compose[@]}" ps -q db)"
[[ -n "$db_id_before" ]] || exit 1
"${compose[@]}" config --format json > "$scratch/current.json"
python3 -I -B -c "$3" stage "$managed_env" "$scratch/next.env"
export EFHC_ENV_FILE="$scratch/next.env"
release_config "$active_identity"
"${compose[@]}" config --format json > "$scratch/next.json"
python3 -I -B -c "$3" compare "$scratch/current.json" "$scratch/next.json"
printf 'ONLY_AUTH_FLAGS_CHANGED\n'
install -m 600 -- "$managed_env" "$scratch/previous.env"
printf '%s\n' "$scratch" > "$pending"
applying=true
mv -T -- "$scratch/next.env" "$managed_env"
export EFHC_ENV_FILE="$managed_env"
release_config "$active_identity"
restart_runtime
probe after
[[ "$(database_volumes)" == "$db_before" && "$("${compose[@]}" ps -q db)" == "$db_id_before" ]] || exit 1
rm -f -- "$pending"
applying=false
printf 'AUTH_ENABLED_INVALID_REJECTED_DB_UNCHANGED_HEALTHY\n'
'''

COMMON = recovery.recovery_paths(prior.POST_COMMON) + r'''
auth_dir=root/"auth-flags-repair"
auth_state=auth_dir/"status.json"
auth_work=auth_dir/"work.py"
def auth_save(data):
    path=auth_dir/".next"
    put(path,pure(data));os.replace(path,auth_state);sync_dir(auth_dir)
def auth_status():
    if not os.path.lexists(auth_dir):return {"status":"NOT_STARTED"}
    safe(auth_dir,True)
    return read_metadata(auth_state)
'''
START = COMMON + r'''
if os.path.lexists(auth_dir):
    print(json.dumps(auth_status(),separators=(",",":")));raise SystemExit(0)
if not successful_worker():raise ValueError("install not confirmed")
auth_dir.mkdir(mode=0o700)
put(auth_work,WORK_CODE.encode("utf-8"))
auth_save({"status":"PENDING"});sync_dir(root)
subprocess.run(["/usr/bin/systemd-run","--quiet","--no-block",
    "--unit=efhc-release-auth-flags-"+OPERATION,
    "--property=Type=exec","--property=RuntimeMaxSec=780",
    "--property=StandardOutput=null","--property=StandardError=null",
    "--property=UMask=0077","/usr/bin/python3","-I","-B",str(auth_work)],
    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=30,env=COMMAND_ENV)
print(json.dumps(auth_status(),separators=(",",":")))
'''
STATUS = COMMON + r'''
print(json.dumps(auth_status(),separators=(",",":")))
'''
WORK = COMMON + r'''
if auth_status()!={"status":"PENDING"} or not successful_worker():raise SystemExit(1)
auth_save({"status":"RUNNING"})
try:
    completed=subprocess.run(["/bin/bash","-c",SHELL_CODE,"efhc-auth",SOURCE,VERSION,POLICY_CODE,PROBE_CODE],
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        timeout=690,env=COMMAND_ENV,close_fds=True)
    lines=completed.stdout.decode("ascii").splitlines()
    if completed.returncode==0 and "AUTH_ENABLED_INVALID_REJECTED_DB_UNCHANGED_HEALTHY" in lines and "ONLY_AUTH_FLAGS_CHANGED" in lines and "DISABLED_CONFIRMED" in lines:
        auth_save({"status":"SUCCEEDED","disabled_before":True,"only_auth_flags_changed":True,"invalid_credentials_rejected":True,"db_unchanged":True,"health_ok":True})
    elif completed.returncode==0 and lines==["ALREADY_ENABLED"]:
        auth_save({"status":"ALREADY_ENABLED"})
    elif "ROLLBACK_NEEDS_ATTENTION" in lines:auth_save({"status":"ROLLBACK_NEEDS_ATTENTION"})
    elif "ROLLED_BACK" in lines:auth_save({"status":"ROLLED_BACK"})
    elif completed.returncode==0 and "PRECONDITION_UNPROVEN" in lines:auth_save({"status":"PRECONDITION_UNPROVEN"})
    elif "ONLY_AUTH_FLAGS_CHANGED" not in lines:auth_save({"status":"BLOCKED_BEFORE_CHANGE"})
    else:auth_save({"status":"RECONCILE_REQUIRED"})
except Exception:auth_save({"status":"RECONCILE_REQUIRED"})
'''

def read_result(raw):
    data=json.loads(raw)
    statuses={"NOT_STARTED","PENDING","RUNNING","SUCCEEDED","ALREADY_ENABLED",
              "ROLLBACK_NEEDS_ATTENTION","ROLLED_BACK","PRECONDITION_UNPROVEN",
              "BLOCKED_BEFORE_CHANGE","RECONCILE_REQUIRED"}
    if not isinstance(data,dict) or data.get("status") not in statuses:
        raise ValueError("status")
    flags={"disabled_before","only_auth_flags_changed","invalid_credentials_rejected","db_unchanged","health_ok"}
    if data["status"]=="SUCCEEDED":
        if set(data)!={"status"}|flags or not all(data[k] is True for k in flags):raise ValueError("proof")
    elif set(data)!={"status"}:raise ValueError("status fields")
    return data

def start(control):
    def watch():
        try:
            transport=prior.transport_for(control)
            work=recovery.constants()+"SHELL_CODE="+repr(SHELL)+"\nPOLICY_CODE="+repr(POLICY)+"\nPROBE_CODE="+repr(PROBE)+"\n"+WORK
            command=recovery.fixed_command("WORK_CODE="+repr(work)+"\n"+START)
            result=read_result(transport.call(command,b"",60))
            recovery.publish("BRIDGE_RELEASE_AUTH_FLAGS",result)
            while result["status"] in {"PENDING","RUNNING"}:
                time.sleep(10)
                next_result=read_result(transport.call(recovery.fixed_command(STATUS),b"",40))
                if next_result!=result:
                    recovery.publish("BRIDGE_RELEASE_AUTH_FLAGS",next_result)
                    result=next_result
        except Exception:
            print("BRIDGE_RELEASE_AUTH_FLAGS_UNKNOWN_NO_RETRY",flush=True)
    threading.Thread(target=watch,daemon=True).start()
