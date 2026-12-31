"""Bounded OWNER requested forwarding settings correction."""
import json
import threading
import time
from . import release_apply as prior
from . import release_apply_recovery as recovery
SOURCE_101 = '7b9e2eaa450541bba45ad806a4b9ac2449f175a0'
VERSION_101 = '1.0.1'
BOT_CODE = '"""One bounded reversible Telegram settings reconciliation; no messages sent."""\nimport asyncio, json, sys\nfrom urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler\nfrom app.core.config_core import get_settings\nfrom app.core.database_core import get_session_factory\nfrom app.identity.reserved_global_ids import SUPERADMIN_GLOBAL_ID_DB, SUPERADMIN_TELEGRAM_ID_TEXT\nfrom app.models.identity_models import UserIdentity\nfrom app.crud.referrals_crud import read_referral_code\nfrom app.services.referral_service import build_referral_link\nfrom app.bot.referral_invites import inline_invitation, invite_keyboard\nfrom sqlalchemy import select\n\nclass NoRedirect(HTTPRedirectHandler):\n    def redirect_request(self, *args, **kwargs): return None\n\ns = get_settings()\nopener = build_opener(ProxyHandler({}), NoRedirect())\ndef method(name, payload=None):\n    req = Request(\'https://api.telegram.org/bot\' + str(s.BOT_TOKEN) + \'/\' + name,\n        data=None if payload is None else json.dumps(payload).encode(),\n        headers={\'Content-Type\': \'application/json\'})\n    with opener.open(req, timeout=20) as response:\n        data = json.loads(response.read(65536))\n    if data.get(\'ok\') is not True: raise ValueError(\'api failure\')\n    return data[\'result\']\n\nasync def main():\n    result = {\'status\':\'BLOCKED_BEFORE_CHANGE\'}\n    try:\n        me = method(\'getMe\')\n        assert me[\'username\'].casefold() == \'efhc_bot\' and me[\'is_bot\']\n        assert s.WEBAPP_URL == \'https://efhc.link\'\n        enabled = me.get(\'supports_inline_queries\') is True\n        async with get_session_factory()() as db:\n            subjects = (await db.scalars(select(UserIdentity.provider_subject).where(\n                UserIdentity.global_id == SUPERADMIN_GLOBAL_ID_DB,\n                UserIdentity.provider == \'telegram\',\n                UserIdentity.status == \'active\',\n                UserIdentity.is_verified.is_(True)))).all()\n            assert subjects == [SUPERADMIN_TELEGRAM_ID_TEXT]\n            code = await read_referral_code(db, SUPERADMIN_GLOBAL_ID_DB)\n            assert code\n        link = build_referral_link(code)\n        assert link.startswith(\'https://t.me/efhc_bot?start=ref_\')\n        vulnerable = invite_keyboard(\'ru\', link, allow_share=True)\n        safe = invite_keyboard(\'ru\', link, allow_share=False)\n        assert vulnerable.inline_keyboard[1][0].switch_inline_query_chosen_chat\n        assert len(safe.inline_keyboard) == 1 and safe.inline_keyboard[0][0].url == link\n        async def prepared():\n            from aiogram import Bot\n            bot = Bot(str(s.BOT_TOKEN))\n            try:\n                data = await asyncio.wait_for(bot.save_prepared_inline_message(\n                    user_id=int(subjects[0]), result=inline_invitation(\'ru\', link),\n                    allow_user_chats=True, allow_group_chats=True,\n                    allow_channel_chats=True, allow_bot_chats=False), timeout=20)\n                return bool(data.id) and bool(data.expiration_date)\n            except Exception: return False\n            finally: await bot.session.close()\n        prior_prepared = await prepared()\n        if not enabled:\n            print(json.dumps({\'status\':\'ALREADY_DISABLED\',\'prepared\':prior_prepared,\'url_only\':True})); return\n        if not prior_prepared:\n            print(json.dumps({\'status\':\'PREPARED_BEFORE_FAILED\'})); return\n        try:\n            assert method(\'setMySettings\', {\'supports_inline_queries\': False}) is True\n            after = method(\'getMe\')\n            assert after[\'username\'].casefold() == \'efhc_bot\' and not after.get(\'supports_inline_queries\')\n            assert after.get(\'can_join_groups\') == me.get(\'can_join_groups\')\n            assert await prepared()\n            result = {\'status\':\'SUCCEEDED\',\'inline_disabled\':True,\'prepared\':True,\'url_only\':True}\n        except Exception:\n            try:\n                restore = {\'supports_inline_queries\': True}\n                if isinstance(me.get(\'inline_query_placeholder\'), str): restore[\'inline_query_placeholder\'] = me[\'inline_query_placeholder\']\n                assert method(\'setMySettings\', restore) is True\n                assert method(\'getMe\').get(\'supports_inline_queries\') is True\n                result = {\'status\':\'ROLLED_BACK\'}\n            except Exception:\n                result = {\'status\':\'RECONCILE_REQUIRED\'}\n    except Exception: pass\n    print(json.dumps(result))\nasyncio.run(main())\n'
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
ref_dir=root/'referral-forward-repair-101'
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
subprocess.run(['/usr/bin/systemd-run','--quiet','--no-block','--unit=efhc-referral-forward-repair-101','--property=Type=exec','--property=RuntimeMaxSec=780','--property=StandardOutput=null','--property=StandardError=null','--property=UMask=0077','/usr/bin/python3','-I','-B',str(ref_work)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=30,env=COMMAND_ENV)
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
        elif data.get('status') in {'BLOCKED_BEFORE_CHANGE','PREPARED_BEFORE_FAILED','ROLLED_BACK','RECONCILE_REQUIRED','ALREADY_DISABLED'}: result={'status':data['status']}
        else: result={'status':'RECONCILE_REQUIRED'}
    else: result={'status':'RECONCILE_REQUIRED'}
    ref_save(result)
except Exception: ref_save({'status':'RECONCILE_REQUIRED'})
'''
def read_result(raw):
    data=json.loads(raw)
    if not isinstance(data,dict) or data.get('status') not in {'NOT_STARTED','PENDING','RUNNING','SUCCEEDED','ALREADY_DISABLED','BLOCKED_BEFORE_CHANGE','PREPARED_BEFORE_FAILED','ROLLED_BACK','RECONCILE_REQUIRED'}: raise ValueError('status')
    if data['status']=='SUCCEEDED' and data!={'status':'SUCCEEDED','inline_disabled':True,'prepared':True,'url_only':True}: raise ValueError('proof')
    if data['status']!='SUCCEEDED' and set(data)!={'status'}: raise ValueError('fields')
    return data

def start(control):
    def watch():
        try:
            transport=prior.transport_for(control)
            work=recovery.constants()+'SOURCE_NEW='+repr(SOURCE_101)+'\nVERSION_NEW='+repr(VERSION_101)+'\nSHELL_CODE='+repr(SHELL)+'\nBOT_CODE='+repr(BOT_CODE)+'\n'+WORK
            result=read_result(transport.call(recovery.fixed_command('WORK_CODE='+repr(work)+'\n'+START),b'',60))
            recovery.publish('BRIDGE_REFERRAL_FORWARD_REPAIR',result)
            while result['status'] in {'PENDING','RUNNING'}:
                time.sleep(10)
                nxt=read_result(transport.call(recovery.fixed_command(STATUS),b'',40))
                if nxt!=result: recovery.publish('BRIDGE_REFERRAL_FORWARD_REPAIR',nxt); result=nxt
        except Exception: print('BRIDGE_REFERRAL_FORWARD_UNKNOWN_NO_RETRY',flush=True)
    threading.Thread(target=watch,daemon=True).start()
