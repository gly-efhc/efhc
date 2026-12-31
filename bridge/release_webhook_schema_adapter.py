"""OWNER-approved, exact in-memory adaptation of signed webhook register."""
import json
import re
from . import release_apply_recovery as recovery
from . import release_apply as prior

ADAPTER = r"""
import json,re,sys
from pathlib import Path
from urllib.request import ProxyHandler,build_opener
sys.path.insert(0,str(Path(sys.argv[1]).resolve()))
import telegram_webhook as canonical
document=json.load(sys.stdin)
backend=canonical.environment(document,"backend")
proxy=canonical.environment(document,"proxy")
token=(backend.get("TELEGRAM_BOT_TOKEN",backend.get("BOT_TOKEN")) or "").strip()
secret=(backend.get("TELEGRAM_WEBHOOK_SECRET",backend.get("WEBHOOK_SECRET")) or "").strip()
target="https://api.efhc.link/api/tg/webhook"
result={"status":"BLOCKED_NO_SET","normalized_probe":False,
        "empty_before_set":False,"set_called":False,"readback":False}
class AlreadyExpected(Exception): pass
class ForeignWebhook(Exception): pass
if (proxy.get("API_DOMAIN")!="api.efhc.link"
        or backend.get("BOT_USERNAME","").casefold()!="efhc_bot"
        or not re.fullmatch(r"\d+:[A-Za-z0-9_-]+",token)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}",secret)):
    print(json.dumps(result,separators=(",",":")));sys.exit(0)
original=canonical.request_json
base="https://api.telegram.org/bot"+token
def current_url(code,body):
    if code!=200 or not isinstance(body,dict) or body.get("ok") is not True:
        raise ValueError("readback")
    value=body.get("result",{}).get("url")
    if not isinstance(value,str):
        raise ValueError("readback")
    return value
def require_empty(code,body):
    current=current_url(code,body)
    if current==target:
        raise AlreadyExpected
    if current!="":
        raise ForeignWebhook
def guarded(opener,url,data=None,headers=None):
    if url==target and data==b"[]":
        if (headers or {}).get("X-Telegram-Bot-Api-Secret-Token")!=secret:
            raise ValueError("probe secret")
        code,body=original(opener,url,data,headers)
        # Only the exact live proven invalid-update envelope is normalized.
        # No other HTTP status, code, URL or request is ever adapted.
        if (code==400 and type(body) is dict and set(body)=={"error","message"}
                and body["message"]=="INVALID_TELEGRAM_UPDATE"):
            result["normalized_probe"]=True
            return 400,{"detail":"INVALID_TELEGRAM_UPDATE"}
        raise ValueError("unproven probe")
    if url==base+"/getWebhookInfo" and data is None:
        code,body=original(opener,url,data,headers)
        if not result["set_called"]:
            if not result["normalized_probe"]: raise ValueError("probe required")
            require_empty(code,body)
            result["empty_before_set"]=True
        elif current_url(code,body)==target:
            result["readback"]=True
        return code,body
    if url==base+"/setWebhook" and data is not None:
        if (not result["normalized_probe"] or not result["empty_before_set"]
                or result["set_called"]):
            raise ValueError("set guard")
        request=json.loads(data)
        required={"url","secret_token","drop_pending_updates"}
        if (set(request)-required-{"max_connections"} or required-set(request)
                or request["url"]!=target or request["secret_token"]!=secret
                or request["drop_pending_updates"] is not False):
            raise ValueError("set target guard")
        if "max_connections" in request and (
                type(request["max_connections"]) is not int
                or not 1<=request["max_connections"]<=100):
            raise ValueError("set connection guard")
        # Fresh empty check immediately before the sole set call.
        code,body=original(opener,base+"/getWebhookInfo")
        require_empty(code,body)
        result["set_called"]=True
        return original(opener,url,data,headers)
    raise ValueError("unapproved canonical request")
canonical.request_json=guarded
try:
    url=canonical.register(document,
        build_opener(ProxyHandler({}),canonical.NoRedirect()),
        allow_replace=False)
    if url==target and all(result[k] for k in (
            "normalized_probe","empty_before_set","set_called","readback")):
        result["status"]="CONFIRMED"
    else:
        result["status"]="UNCONFIRMED_NO_RETRY" if result["set_called"] else "BLOCKED_NO_SET"
except AlreadyExpected:
    result["status"]="ALREADY_EXPECTED"
    result["readback"]=True
except ForeignWebhook:
    result["status"]="FOREIGN_PRESERVED"
except Exception:
    result["status"]="UNCONFIRMED_NO_RETRY" if result["set_called"] else "BLOCKED_NO_SET"
print(json.dumps(result,separators=(",",":")))
"""

SHELL = r"""
set -euo pipefail
umask 077
script_dir=/opt/efhc/current/scripts/release
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
prepare_release_home
active_release
[[ "$active_identity" == "$2" && "$active_version" == "$3" ]] || exit 1
use_project existing
use_managed_env
root="$active"
cd -- "$root"
release_config "$active_identity"
pending="$release_home/shared/domain-change.pending"
[[ ! -e "$pending" && ! -L "$pending" ]] || exit 1
"${compose[@]}" config --format json | /usr/bin/python3 -I -B -c "$1" "$active/scripts/release"
"""

SCRIPT = recovery.recovery_paths(prior.POST_COMMON) + r"""
marker=post_dir/"webhook-schema-adapter.json"
def record(data):
    temp=post_dir/".webhook-schema-next"
    put(temp,pure(data));os.replace(temp,marker);sync_dir(post_dir)
def run_adapter():
    if not successful_worker(): raise ValueError("install unproven")
    health=post_status()
    if not all(health.get(field) is True for field in
               ("health_ok","db_local","https_app","https_api","bot_identity")):
        raise ValueError("postcheck unproven")
    if os.path.lexists(marker):
        return read_metadata(marker)
    # Prior read-only proof established EMPTY and exact HTTP400 semantic
    # error; the adapter revalidates both just before any canonical set.
    put(marker,pure({"status":"ATTEMPTED_NO_RETRY"}));sync_dir(post_dir)
    result=subprocess.run(["/bin/bash","-c",SHELL_CODE,"efhc-webhook",
                           ADAPTER_CODE,SOURCE,VERSION],
                          stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,timeout=120,
                          env=COMMAND_ENV,close_fds=True)
    if result.returncode or not 0<len(result.stdout)<=4096:
        return {"status":"UNKNOWN_NO_RETRY"}
    data=json.loads(result.stdout)
    keys={"status","normalized_probe","empty_before_set","set_called","readback"}
    states={"CONFIRMED","ALREADY_EXPECTED","FOREIGN_PRESERVED",
            "UNCONFIRMED_NO_RETRY","BLOCKED_NO_SET"}
    if (set(data)!=keys or data["status"] not in states
            or any(type(data[k]) is not bool for k in keys-{"status"})):
        return {"status":"UNKNOWN_NO_RETRY"}
    record(data)
    return data
try:
    print(json.dumps(run_adapter(),separators=(",",":")))
except Exception:
    print('{"status":"UNKNOWN_NO_RETRY"}')
"""


def apply(control):
    try:
        command=recovery.fixed_command(
            "ADAPTER_CODE="+repr(ADAPTER)+"\nSHELL_CODE="+repr(SHELL)+"\n"+SCRIPT)
        raw=prior.transport_for(control).call(command,b"",150)
        data=json.loads(raw)
        states={"CONFIRMED","ALREADY_EXPECTED","FOREIGN_PRESERVED",
                "UNCONFIRMED_NO_RETRY","BLOCKED_NO_SET","ATTEMPTED_NO_RETRY",
                "UNKNOWN_NO_RETRY"}
        if not isinstance(data,dict) or data.get("status") not in states:
            raise ValueError("invalid status")
        keys={"status","normalized_probe","empty_before_set","set_called","readback"}
        if set(data)-keys or any(type(v) is not bool for k,v in data.items() if k!="status"):
            raise ValueError("invalid flags")
        if data["status"]=="CONFIRMED" and (
                set(data)!=keys or not all(data[k] for k in keys-{"status"})):
            raise ValueError("unproven webhook")
        return data
    except Exception:
        return {"status":"UNKNOWN_NO_RETRY"}
