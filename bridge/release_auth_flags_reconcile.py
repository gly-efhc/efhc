"""Reconcile proven no-write auth repair: allow only exact Compose x-runtime env_file metadata."""
import json
import threading
import time
from . import release_apply as prior
from . import release_apply_recovery as recovery
from . import release_auth_flags as first

OLD = '    if before!=after: raise ValueError("unrelated compose change")'
NEW = r'''
    if before!=after:
        old_path,new_path=sys.argv[4:6]
        old_extension=before.get("x-runtime")
        new_extension=after.get("x-runtime")
        def path_pair(a,b):
            if type(a) is str and type(b) is str: return a==old_path and b==new_path
            if isinstance(a,list) and isinstance(b,list) and len(a)==len(b)==1:
                return path_pair(a[0],b[0])
            if isinstance(a,dict) and isinstance(b,dict) and "path" in a and "path" in b:
                aa=dict(a);bb=dict(b)
                return path_pair(aa.pop("path"),bb.pop("path")) and aa==bb
            return False
        if not (isinstance(old_extension,dict) and isinstance(new_extension,dict)
                and "env_file" in old_extension and "env_file" in new_extension
                and path_pair(old_extension["env_file"],new_extension["env_file"])):
            # Emit structural path categories only, never values or unknown key names.
            raise ValueError("unapproved compose difference")
        old_extension["env_file"]=new_extension["env_file"]
        if before!=after:raise ValueError("additional compose difference")
        print("COMPOSE_EXTENSION_PATH_NORMALIZED")
'''
def exact_replace(source,old,new):
    if source.count(old)!=1:raise ValueError("source contract")
    return source.replace(old,new)
POLICY=exact_replace(first.POLICY,OLD,NEW)
SHELL=exact_replace(first.SHELL,
    'compare "$scratch/current.json" "$scratch/next.json"',
    'compare "$scratch/current.json" "$scratch/next.json" "$managed_env" "$scratch/next.env"')
def retry_path(code):
    return exact_replace(code,'auth_dir=root/"auth-flags-repair"','auth_dir=root/"auth-flags-repair-2"')
START=retry_path(first.START)
START=exact_replace(START,'if not successful_worker():raise ValueError("install not confirmed")',
    'if not successful_worker():raise ValueError("install not confirmed")\nif read_metadata(root/"auth-flags-repair/status.json")!={"status":"BLOCKED_BEFORE_CHANGE"}:\n    raise ValueError("prior no-write result required")')
START=exact_replace(START,'"--unit=efhc-release-auth-flags-"+OPERATION','"--unit=efhc-release-auth-flags-retry-"+OPERATION')
STATUS=retry_path(first.STATUS)
WORK=retry_path(first.WORK)
WORK=exact_replace(WORK,'and "DISABLED_CONFIRMED" in lines:', 'and "DISABLED_CONFIRMED" in lines and "COMPOSE_EXTENSION_PATH_NORMALIZED" in lines:')
# No success if the proven extension exceptional case was not observed.
# Require the normalization before the actual write, not merely in readback.
SHELL=exact_replace(SHELL,'python3 -I -B -c "$3" compare "$scratch/current.json" "$scratch/next.json" "$managed_env" "$scratch/next.env"',
'''delta="$(python3 -I -B -c "$3" compare "$scratch/current.json" "$scratch/next.json" "$managed_env" "$scratch/next.env")"
[[ "$delta" == COMPOSE_EXTENSION_PATH_NORMALIZED ]] || exit 1
printf '%s\\n' "$delta"''')
def start(control):
    def watch():
        try:
            transport=prior.transport_for(control)
            work=recovery.constants()+"SHELL_CODE="+repr(SHELL)+"\nPOLICY_CODE="+repr(POLICY)+"\nPROBE_CODE="+repr(first.PROBE)+"\n"+WORK
            command=recovery.fixed_command("WORK_CODE="+repr(work)+"\n"+START)
            result=first.read_result(transport.call(command,b"",60))
            recovery.publish("BRIDGE_RELEASE_AUTH_RECONCILE",result)
            while result["status"] in {"PENDING","RUNNING"}:
                time.sleep(10)
                next_result=first.read_result(transport.call(recovery.fixed_command(STATUS),b"",40))
                if next_result!=result:
                    recovery.publish("BRIDGE_RELEASE_AUTH_RECONCILE",next_result)
                    result=next_result
        except Exception:
            print("BRIDGE_RELEASE_AUTH_RECONCILE_UNKNOWN_NO_RETRY",flush=True)
    threading.Thread(target=watch,daemon=True).start()
