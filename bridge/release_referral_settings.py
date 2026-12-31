"""Bounded OWNER requested forwarding settings correction."""
import json
import threading
import time
from . import release_apply as prior
from . import release_apply_recovery as recovery
SOURCE_101 = '7b9e2eaa450541bba45ad806a4b9ac2449f175a0'
VERSION_101 = '1.0.1'
BOT_CODE = "import json,os,sys\nfrom urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler\nclass NoRedirect(HTTPRedirectHandler):\n def redirect_request(self,*args,**kwargs): return None\ntry:\n token=os.environ['TELEGRAM_BOT_TOKEN']; opener=build_opener(ProxyHandler({}),NoRedirect())\n def method(name,payload=None):\n  req=Request('https://api.telegram.org/bot'+token+'/'+name,data=None if payload is None else json.dumps(payload).encode(),headers={'Content-Type':'application/json'})\n  with opener.open(req,timeout=12) as r: data=json.loads(r.read(16385))\n  if data.get('ok') is not True: raise ValueError('api')\n  return data['result']\n me=method('getMe'); assert me.get('is_bot') is True and me.get('username','').casefold()=='efhc_bot'\n if not me.get('supports_inline_queries'):\n  print(json.dumps({'status':'ALREADY_DISABLED'})); sys.exit(0)\n try:\n  assert method('setMySettings',{'supports_inline_queries':False}) is True\n except Exception:\n  pass\n after=method('getMe')\n assert after.get('username','').casefold()=='efhc_bot' and after.get('can_join_groups') == me.get('can_join_groups')\n print(json.dumps({'status':'DISABLED_VERIFIED' if not after.get('supports_inline_queries') else 'SETTING_UNCHANGED'}))\nexcept Exception:\n print(json.dumps({'status':'READBACK_UNAVAILABLE'}))\n"
SHELL = r"""
set -euo pipefail
umask 077
script_dir=/opt/efhc/current/scripts/release
source "$script_dir/runtime.sh"
source "$script_dir/managed.sh"
prepare_release_home; active_release
[[ "$active_identity" == "$1" && "$active_version" == "$2" ]] || exit 1
use_project existing; use_managed_env; check_private_file "$EFHC_ENV_FILE"
cd -- "$active"; release_config "$active_identity"
[[ ! -e "$release_home/shared/domain-change.pending" ]] || exit 1
[[ ! -f "$release_home/update.state" || "$(head -n 1 -- "$release_home/update.state")" == SUCCESS ]] || exit 1
"${compose[@]}" exec -T backend python -c "$3"
"""
COMMON = recovery.recovery_paths(prior.POST_COMMON) + r'''
ref_dir=root/'referral-forward-settings-101'
ref_state=ref_dir/'status.json'
ref_work=ref_dir/'work.py'
def ref_save(data):
    temp=ref_dir/'.next'; put(temp,pure(data)); os.replace(temp,ref_state); sync_dir(ref_dir)
def ref_status():
    if not os.path.lexists(ref_dir): return {'status':'NOT_STARTED'}
    safe(ref_dir,True); return read_metadata(ref_state)
'''
START=COMMON+r'''
if os.path.lexists(ref_dir): print(json.dumps(ref_status(),separators=(',',':'))); raise SystemExit(0)
ref_dir.mkdir(mode=0o700); put(ref_work,WORK_CODE.encode('utf-8')); ref_save({'status':'PENDING'}); sync_dir(root)
subprocess.run(['/usr/bin/systemd-run','--quiet','--no-block','--unit=efhc-referral-forward-settings-101','--property=Type=exec','--property=RuntimeMaxSec=780','--property=StandardOutput=null','--property=StandardError=null','--property=UMask=0077','/usr/bin/python3','-I','-B',str(ref_work)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=30,env=COMMAND_ENV)
print(json.dumps(ref_status(),separators=(',',':')))
'''
STATUS=COMMON+r'''
print(json.dumps(ref_status(),separators=(',',':')))
'''
WORK=COMMON+r'''
if ref_status()!={'status':'PENDING'}: raise SystemExit(1)
ref_save({'status':'RUNNING'})
try:
    p=subprocess.run(['/bin/bash','-c',SHELL_CODE,'efhc-referral-forward',SOURCE_NEW,VERSION_NEW,BOT_CODE],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=140,env=COMMAND_ENV,close_fds=True)
    if p.returncode==0:
        data=json.loads(p.stdout.decode('ascii').splitlines()[-1])
        if data.get('status')=='SUCCEEDED' and data=={'status':'SUCCEEDED','inline_disabled':True,'prepared':True,'url_only':True}: result=data
        elif data.get('status') in {'BLOCKED_BEFORE_CHANGE','DISABLED_VERIFIED','SETTING_UNCHANGED','READBACK_UNAVAILABLE','ROLLED_BACK','RECONCILE_REQUIRED','ALREADY_DISABLED'}: result={'status':data['status']}
        else: result={'status':'RECONCILE_REQUIRED'}
    else: result={'status':'RECONCILE_REQUIRED'}
    ref_save(result)
except Exception: ref_save({'status':'RECONCILE_REQUIRED'})
'''
def read_result(raw):
    data=json.loads(raw)
    if not isinstance(data,dict) or data.get('status') not in {'NOT_STARTED','PENDING','RUNNING','SUCCEEDED','ALREADY_DISABLED','BLOCKED_BEFORE_CHANGE','DISABLED_VERIFIED','SETTING_UNCHANGED','READBACK_UNAVAILABLE','ROLLED_BACK','RECONCILE_REQUIRED'}: raise ValueError('status')
    if data['status']=='SUCCEEDED' and data!={'status':'SUCCEEDED','inline_disabled':True,'prepared':True,'url_only':True}: raise ValueError('proof')
    if data['status']!='SUCCEEDED' and set(data)!={'status'}: raise ValueError('fields')
    return data

def start(control):
    def watch():
        try:
            transport=prior.transport_for(control)
            work=recovery.constants()+'SOURCE_NEW='+repr(SOURCE_101)+'\nVERSION_NEW='+repr(VERSION_101)+'\nSHELL_CODE='+repr(SHELL)+'\nBOT_CODE='+repr(BOT_CODE)+'\n'+WORK
            result=read_result(transport.call(recovery.fixed_command('WORK_CODE='+repr(work)+'\n'+START),b'',60))
            recovery.publish('BRIDGE_REFERRAL_FORWARD_SETTINGS',result)
            while result['status'] in {'PENDING','RUNNING'}:
                time.sleep(10)
                nxt=read_result(transport.call(recovery.fixed_command(STATUS),b'',40))
                if nxt!=result: recovery.publish('BRIDGE_REFERRAL_FORWARD_SETTINGS',nxt); result=nxt
        except Exception: print('BRIDGE_REFERRAL_FORWARD_SETTINGS_UNKNOWN_NO_RETRY',flush=True)
    threading.Thread(target=watch,daemon=True).start()
