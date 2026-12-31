"""Read-only release auth preflight and TON transport proof."""
import json
import threading
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_auth_flags as repair

PROBE = r'''
import json,os
from urllib.request import Request,build_opener,ProxyHandler
from urllib.error import HTTPError
from app.core.config_core import get_settings
s=get_settings()
flags=s.AUTH_PROVIDER_FLAGS
out={"telegram_enabled":flags.get("telegram") is True,"ton_enabled":flags.get("ton") is True,"empty_flags":flags=={},"auth_http":0,"disabled_error":False,"invalid_error":False,"ton_mainnet":False,"ton_api_ok":False}
def contains(x,want):
    if isinstance(x,dict):return any(contains(v,want) for v in x.values())
    if isinstance(x,list):return any(contains(v,want) for v in x)
    return x==want
opener=build_opener(ProxyHandler({}))
try:
    req=Request("http://127.0.0.1:8000/api/auth/telegram/session",data=b"{}",headers={"Content-Type":"application/json","X-Telegram-Init-Data":"efhc_invalid_probe"})
    with opener.open(req,timeout=10) as response:out["auth_http"]=response.status
except HTTPError as e:
    out["auth_http"]=e.code
    try:
        body=json.loads(e.read(8193))
        out["disabled_error"]=contains(body,"auth.provider_disabled")
        out["invalid_error"]=contains(body,"auth.telegram_init_data_invalid")
    except Exception:pass
except Exception:pass
try:
    out["ton_mainnet"]=str(s.TON_NETWORK).lower()=="mainnet"
    req=Request("https://tonapi.io/v2/blockchain/masterchain-head",headers={"Authorization":"Bearer "+s.TON_API_KEY})
    with opener.open(req,timeout=15) as r:
        body=json.loads(r.read(65537))
        out["ton_api_ok"]=r.status==200 and type(body.get("seqno")) is int
except Exception:pass
print(json.dumps(out,separators=(",",":")))
'''

DIFF = r'''
import json,sys
from pathlib import Path
a,b=(json.loads(Path(p).read_bytes()) for p in sys.argv[1:3])
for name in ("backend","scheduler","migrate"):
    env=a["services"][name]["environment"]
    env["AUTH_PROVIDER_FLAGS"]='{"telegram":true,"ton":true}'
def diff(a,b,path=()):
    if type(a)!=type(b):return [path]
    if isinstance(a,dict):
        return [p for k in a.keys()|b.keys() for p in (diff(a[k],b[k],path+(k,)) if k in a and k in b else [path+(k,)])]
    if a!=b:return [path]
    return []
paths=diff(a,b)
safe_set={("services",n,"env_file") for n in ("backend","scheduler","migrate")}
print(json.dumps({"compares":not paths,"only_env_file_path":bool(paths) and all(p in safe_set for p in paths),"other_diff_count":sum(p not in safe_set for p in paths)},separators=(",",":")))
'''

SHELL = r'''
set -euo pipefail
umask 077
step=BEGIN
trap 'printf "STOP_STEP:%s\n" "$step"' EXIT
script_dir=/opt/efhc/current/scripts/release
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
step=LOCK
prepare_release_home
step=ACTIVE
active_release
[[ "$active_identity" == "$1" && "$active_version" == "$2" ]]
step=PROJECT
use_project existing
use_managed_env
managed_env="$EFHC_ENV_FILE"
check_private_file "$managed_env"
root="$active"
cd -- "$root"
step=CONFIG
release_config "$active_identity"
step=PENDING
pending="$release_home/shared/domain-change.pending"
[[ ! -e "$pending" && ! -L "$pending" ]]
step=UPDATE_STATE
if [[ -f "$release_home/update.state" ]]; then
  case "$(head -n 1 -- "$release_home/update.state")" in
    SUCCESS|FAILED_BEFORE_COMMIT|ROLLED_BACK) ;;
    *) exit 1 ;;
  esac
fi
step=PROBE
"${compose[@]}" exec -T backend python -c "$4" | tail -n 1
step=MANIFEST
if ! curl --silent --show-error --fail --max-time 15 --resolve efhc.link:443:127.0.0.1 https://efhc.link/api/tonconnect-manifest |
python3 -I -B -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps({"manifest_ok":d.get("url")=="https://efhc.link" and d.get("name")=="EFHC Bot" and d.get("iconUrl")=="https://efhc.link/icon.png"},separators=(",",":")))' ; then echo '{"manifest_ok":false}'; fi
step=ICON
curl --silent --show-error --fail --max-time 15 --resolve efhc.link:443:127.0.0.1 -o /dev/null https://efhc.link/icon.png && echo '{"icon_ok":true}' || echo '{"icon_ok":false}'
step=FAQ
curl --silent --show-error --fail --max-time 15 --resolve efhc.link:443:127.0.0.1 -o /dev/null https://efhc.link/faq && echo '{"faq_http_ok":true}' || echo '{"faq_http_ok":false}'
step=DB
[[ -n "$(database_volumes)" && -n "$("${compose[@]}" ps -q db)" ]]
step=TEMP
scratch="$(mktemp -d "$release_home/shared/.auth-diagnose.XXXXXXXX")"
trap 'rm -rf -- "$scratch"; printf "STOP_STEP:%s\n" "$step"' EXIT
step=CONFIG_BEFORE
"${compose[@]}" config --format json > "$scratch/current.json"
step=STAGE
python3 -I -B -c "$3" stage "$managed_env" "$scratch/next.env"
step=CONFIG_NEXT
export EFHC_ENV_FILE="$scratch/next.env"
release_config "$active_identity"
"${compose[@]}" config --format json > "$scratch/next.json"
step=COMPARE
python3 -I -B -c "$5" "$scratch/current.json" "$scratch/next.json"
step=COMPLETE
'''

SCRIPT = recovery.recovery_paths(prior.POST_COMMON) + r'''
if not successful_worker():raise ValueError("release not installed")
result=subprocess.run(["/bin/bash","-c",SHELL_CODE,"efhc-read",SOURCE,VERSION,POLICY_CODE,PROBE_CODE,DIFF_CODE],
    stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
    timeout=120,env=COMMAND_ENV,close_fds=True)
allowed={"telegram_enabled","ton_enabled","empty_flags","auth_http","disabled_error","invalid_error","ton_mainnet","ton_api_ok","manifest_ok","icon_ok","faq_http_ok","compares","only_env_file_path","other_diff_count"}
steps={"BEGIN","LOCK","ACTIVE","PROJECT","CONFIG","PENDING","UPDATE_STATE","PROBE","MANIFEST","ICON","FAQ","DB","TEMP","CONFIG_BEFORE","STAGE","CONFIG_NEXT","COMPARE","COMPLETE"}
out={"status":"UNKNOWN"}
for line in result.stdout.decode("ascii").splitlines():
    if line.startswith("STOP_STEP:") and line[10:] in steps:
        out["status"]=line[10:]
    elif line.startswith("{"):
        d=json.loads(line)
        if isinstance(d,dict) and not set(d)-allowed and all(type(v) in (bool,int) for v in d.values()):out.update(d)
print(json.dumps(out,separators=(",",":")))
'''

def start(control):
    def run():
        try:
            command=recovery.fixed_command("SHELL_CODE="+repr(SHELL)+"\nPOLICY_CODE="+repr(repair.POLICY)+"\nPROBE_CODE="+repr(PROBE)+"\nDIFF_CODE="+repr(DIFF)+"\n"+SCRIPT)
            data=json.loads(prior.transport_for(control).call(command,b"",150))
            allowed={"status","telegram_enabled","ton_enabled","empty_flags","auth_http","disabled_error","invalid_error","ton_mainnet","ton_api_ok","manifest_ok","icon_ok","faq_http_ok","compares","only_env_file_path","other_diff_count"}
            if not isinstance(data,dict) or set(data)-allowed or not all(type(v) in (bool,int) for k,v in data.items() if k!="status"):
                raise ValueError("diagnostics")
            recovery.publish("BRIDGE_RELEASE_AUTH_DIAGNOSTICS",data)
        except Exception:
            print("BRIDGE_RELEASE_AUTH_DIAGNOSTICS_UNKNOWN",flush=True)
    threading.Thread(target=run,daemon=True).start()
