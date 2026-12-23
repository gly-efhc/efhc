#!/usr/bin/env python3
"""PUBLIC-only graph control plane. Source Git objects are read, never executed."""
from __future__ import annotations
import argparse, base64, collections, datetime as dt, hashlib, io, json, os, pathlib, re, shutil, stat, subprocess, sys, tempfile, time, unicodedata, urllib.error, urllib.parse, urllib.request, zipfile
from pathlib import Path, PurePosixPath
ROOT=Path.cwd()
TOOL=ROOT/'tools/graphify-public'
POL=json.loads((TOOL/'policy.json').read_text())
WORK=ROOT/'graphify-runtime'
STATE=WORK/'state.json'
REPO=POL['repository']; SOURCE_REF=POL['source_ref']; DERIVED=POL['derived_ref']; RECOVERY=POL['recovery_ref']
TOKEN=os.environ.get('GH_TOKEN','')
MAX_PAGE=POL['query_page_max_bytes']; MAX_PACK=POL['pack_compressed_max_bytes']; MAX_EXPANDED=POL['pack_expanded_max_bytes']
HEX=re.compile(r'^[0-9a-f]+$')
SCHEMA='efhc-graphify-public-pointer'
ART_PREFIX='graphify-public-'
def fail(message):raise SystemExit(message)
def digest(b):return hashlib.sha256(b).hexdigest()
def sha40(v):return isinstance(v,str) and len(v)==40 and bool(HEX.fullmatch(v))
def sha64(v):return isinstance(v,str) and len(v)==64 and bool(HEX.fullmatch(v))
def canon(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
def load(p):return json.loads(p.read_text(encoding='utf-8'))
def save(p,obj):p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(canon(obj)+b'\n')
def out(k,v):
    if isinstance(v,bool):v='true' if v else 'false'
    with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as f:f.write(k+'='+str(v)+'\n')
def check(condition,message):
    if not condition:fail(message)
def git(*args,cwd=None):
    return subprocess.check_output(['git',*args],cwd=cwd or ROOT)
def jsout(kind,obj):print(kind+'='+json.dumps(obj,ensure_ascii=False,sort_keys=True),flush=True)
class ApiRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        check(urllib.parse.urlsplit(newurl).netloc=='api.github.com','unexpected cross-host API redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)
def api(path,allow_missing=False,raw=False):
    check(TOKEN and path.startswith('/repos/'+REPO+'/'),'same-repository token/path required')
    req=urllib.request.Request('https://api.github.com'+path,headers={'Accept':'application/vnd.github.raw+json' if raw else 'application/vnd.github+json','Authorization':'Bearer '+TOKEN,'X-GitHub-Api-Version':'2022-11-28'})
    try:
        with urllib.request.build_opener(ApiRedirect()).open(req,timeout=30) as r:
            b=r.read(MAX_PACK+1);check(len(b)<=MAX_PACK,'API response exceeds bound')
            return b if raw else json.loads(b)
    except urllib.error.HTTPError as e:
        if allow_missing and e.code in (404,410):return None
        fail('GitHub API status '+str(e.code)+' for '+path.split('?')[0])
def ref(name,optional=False):
    check(name in (SOURCE_REF,DERIVED,RECOVERY),'unexpected ref')
    x=api('/repos/'+REPO+'/git/ref/'+name.removeprefix('refs/'),allow_missing=optional)
    if x is None:return None
    check(x['object']['type']=='commit' and sha40(x['object']['sha']),'invalid ref object')
    return x['object']['sha']
def content_at(path,commit,max_bytes=MAX_PAGE):
    check(sha40(commit),'bad commit')
    path='/'.join(urllib.parse.quote(p,safe='') for p in PurePosixPath(path).parts)
    b=api('/repos/'+REPO+'/contents/'+path+'?ref='+commit,raw=True)
    check(len(b)<=max_bytes,'content exceeds bound')
    return b
def artifact_meta(aid,expected_digest=None,prefix=ART_PREFIX,optional=False):
    check(isinstance(aid,int) and aid>0,'invalid artifact id')
    x=api('/repos/'+REPO+'/actions/artifacts/'+str(aid),allow_missing=optional)
    if x is None:return None
    check(x['id']==aid and x['name'].startswith(prefix),'artifact identity/name mismatch')
    if x.get('expired') or dt.datetime.fromisoformat(x['expires_at'].replace('Z','+00:00'))<=dt.datetime.now(dt.timezone.utc):
        if optional:return None
        fail('artifact expired')
    check(x.get('workflow_run',{}).get('repository_id')==int(os.environ['GITHUB_REPOSITORY_ID']),'artifact not same repository')
    d=x.get('digest','').removeprefix('sha256:')
    check(sha64(d) and (expected_digest is None or d==expected_digest),'artifact checksum metadata mismatch')
    return {'id':aid,'name':x['name'],'sha256':d,'size_bytes':x['size_in_bytes'],'expires_at':x['expires_at']}
def fetch_artifact(meta,destination,max_size=MAX_PACK*2):
    check(meta['size_bytes']<=max_size and TOKEN and all(c not in TOKEN for c in ('\n','\r','"')),'artifact exceeds transfer bound or invalid token')
    destination.parent.mkdir(parents=True,exist_ok=True)
    # curl drops Authorization on cross-origin redirect by default; never use --location-trusted.
    cfg='header = "Authorization: Bearer '+TOKEN+'"\nheader = "Accept: application/vnd.github+json"\n'
    subprocess.run(['curl','--config','-','--fail','--location','--silent','--show-error','--max-time','120','--max-filesize',str(max_size),'-o',str(destination),'https://api.github.com/repos/'+REPO+'/actions/artifacts/'+str(meta['id'])+'/zip'],input=cfg.encode(),check=True)
    check(destination.stat().st_size==meta['size_bytes'] and digest(destination.read_bytes())==meta['sha256'],'artifact bytes mismatch')
def safe_name(n):
    p=PurePosixPath(n)
    return bool(n) and not p.is_absolute() and '..' not in p.parts and '\\' not in n and '.git' not in p.parts and not n.endswith('/')
def zip_safe(z,max_expanded=MAX_EXPANDED,max_members=50000):
    infos=z.infolist()
    check(len(infos)<=max_members and len({i.filename for i in infos})==len(infos),'zip member limit or duplicate')
    check(sum(i.file_size for i in infos)<=max_expanded,'zip expanded size bound')
    check(all(safe_name(i.filename) and not stat.S_ISLNK(i.external_attr>>16) for i in infos),'unsafe ZIP member')
def lock_bytes():
    doc=load(TOOL/'requirements.lock.json')
    check(doc.get('schema')=='efhc-official-hashed-requirements' and doc.get('schema_version')==1 and doc.get('sha256')==POL['lock_sha256'],'lock metadata mismatch')
    parts=[]
    for seg in doc['segments']:
        if set(seg)=={'text'} and isinstance(seg['text'],str):parts.append(seg['text'])
        elif set(seg)=={'sha256'} and sha64(seg['sha256']):parts.append(seg['sha256'])
        else:fail('invalid exact lock segment')
    b=''.join(parts).encode()
    check(digest(b)==POL['lock_sha256'],'official lock reconstruction mismatch')
    return b
def tool_identity():
    lock_bytes()
    hs={n:digest((TOOL/n).read_bytes()) for n in ('policy.json','requirements.lock.json','graphify_ci.py','offline_guard/sitecustomize.py')}
    hs['workflow']=digest((ROOT/'.github/workflows/graphify-public.yml').read_bytes())
    return digest(canon(hs)),hs
def selection():
    source=git('rev-parse','HEAD').decode().strip();tree=git('rev-parse','HEAD^{tree}').decode().strip()
    check(source==os.environ['GITHUB_SHA'] and sha40(source) and sha40(tree),'checkout source mismatch')
    files={};tracked={};skipped=collections.Counter()
    for ent in git('ls-tree','-r','-z',source).split(b'\0'):
        if not ent:continue
        hdr,name=ent.split(b'\t',1);mode,kind,oid=hdr.decode().split(' ');p=name.decode();v=PurePosixPath(p)
        check(safe_name(p) and sha40(oid),'unsafe Git tree path')
        tracked[p]={'oid':oid,'mode':mode,'kind':kind}
        if kind!='blob' or mode not in ('100644','100755'):skipped['non_regular']+=1;continue
        if (POL['exclude_hidden'] and any(x.startswith('.') for x in v.parts)) or any(x in POL['excluded_parts'] for x in v.parts) or v.suffix.lower() not in POL['extensions'] or v.name in POL['excluded_names'] or v.name.endswith('.min.js') or any(p.startswith(x) for x in POL['excluded_prefixes']):
            skipped['excluded_by_policy']+=1;continue
        files[p]={'oid':oid,'mode':mode}
    corpus_digest=digest(canon(files))
    tid,components=tool_identity()
    return {'repository':REPO,'role':'PUBLIC','source_sha':source,'source_tree':tree,'corpus_digest':corpus_digest,'tool_identity':tid,'tool_components':components,'files':files,'all_tracked':tracked,'skipped':dict(skipped)}
def pointer_valid(p):
    check(p.get('schema')==SCHEMA and p.get('schema_version')==1 and p.get('repository')==REPO and p.get('role')=='PUBLIC','bad pointer scope')
    for k in ('source_sha','source_tree','graph_source_sha','graph_source_tree'):check(sha40(p.get(k)), 'bad '+k)
    for k in ('corpus_digest','tool_identity','bundle_sha256','graph_sha256','manifest_sha256','index_root_sha256'):check(sha64(p.get(k)), 'bad '+k)
    a=p.get('artifact',{});check(isinstance(a.get('id'),int) and sha64(a.get('sha256')),'bad pointer artifact')
    check(p.get('cache_key')==cache_key(p),'bad pointer cache key')
    return p
def cache_key(p):
    return 'efhc-graphify-public-'+p['tool_identity']+'-'+p['corpus_digest']+'-'+p['bundle_sha256']
def state():return load(STATE)
def put(s):save(STATE,s)
def gate():
    t=time.perf_counter();WORK.mkdir(exist_ok=True)
    check(os.environ['GITHUB_REPOSITORY']==REPO and os.environ['GITHUB_REF']==SOURCE_REF,'only PUBLIC main is authorized')
    cur=selection();head=ref(DERIVED,optional=True);old=None;live=None
    if head:
        old=pointer_valid(json.loads(content_at('current.json',head)))
        root=content_at('index/root.json',head);check(digest(root)==old['index_root_sha256'],'durable index root corrupted')
    same=bool(old and all(cur[k]==old[k] for k in ('corpus_digest','tool_identity')))
    if same or old and old['tool_identity']==cur['tool_identity']:
        live=artifact_meta(old['artifact']['id'],old['artifact']['sha256'],optional=True)
    scheduled=os.environ['GITHUB_EVENT_NAME']=='schedule'
    if ref(SOURCE_REF)!=cur['source_sha']:
        mode='STALE_SOURCE_SKIP'
    elif scheduled and not same:
        mode='SCHEDULE_OUTDATED_SKIP'  # expiry-only job must not index stale/mismatched corpus
    elif not same:mode='BUILD'
    elif not live:mode='RECOVER_EXPIRED'
    else:
        margin=(dt.datetime.fromisoformat(live['expires_at'].replace('Z','+00:00'))-dt.datetime.now(dt.timezone.utc)).total_seconds()/86400
        if scheduled and margin<=POL['expiry_refresh_margin_days']:mode='REFRESH_EXPIRY'
        elif old['source_sha']==cur['source_sha']:mode='NOOP_EXACT'
        else:mode='NOOP_ALIAS'
    restore=bool(old and old['tool_identity']==cur['tool_identity'] and mode in ('BUILD','RECOVER_EXPIRED'))
    s={'cur':cur,'expected_index_ref':head,'old':old,'old_live':live,'mode':mode,'gate_s':time.perf_counter()-t,'invocations':0}
    put(s)
    jsout('GRAPHIFY_GATE',{'mode':mode,'source_sha':cur['source_sha'],'corpus_digest':cur['corpus_digest'],'selected':len(cur['files']),'gate_wall_s':s['gate_s'],'restore_exact_cache':restore})
    out('restore_cache',restore);out('cache_key',old['cache_key'] if restore else '')
def verify_pack(path,pointer=None,extract=None):
    check(path.stat().st_size<=MAX_PACK,'graph pack too large')
    bundle_sha=digest(path.read_bytes())
    if pointer:check(bundle_sha==pointer['bundle_sha256'],'graph pack checksum mismatch')
    with zipfile.ZipFile(path) as z:
        zip_safe(z)
        check('pack-files.json' in z.namelist(),'missing pack file manifest')
        files=json.loads(z.read('pack-files.json'))
        check(set(z.namelist())==set(files)|{'pack-files.json'},'pack manifest set mismatch')
        for n,x in files.items():
            data=z.read(n)
            check(len(data)==x['bytes'] and digest(data)==x['sha256'],'pack entry hash mismatch: '+n)
            if extract is not None:
                dest=extract/n;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
        ident=json.loads(z.read('identity.json'))
        check(ident.get('repository')==REPO and ident.get('role')=='PUBLIC','pack scope mismatch')
        for k,n in (('graph_sha256','graph.json'),('manifest_sha256','manifest.json'),('index_root_sha256','index/root.json')):
            check(sha64(ident.get(k)) and ident[k]==files[n]['sha256'],'pack identity mismatch '+k)
        if pointer:
            for k in ('corpus_digest','tool_identity','graph_source_sha','graph_source_tree','graph_sha256','manifest_sha256','index_root_sha256'):
                check(ident.get(k)==pointer.get(k),'pointer/pack mismatch: '+k)
        return ident
def unpack_outer(outer,dest,pointer):
    with zipfile.ZipFile(outer) as z:
        zip_safe(z,max_expanded=MAX_PACK+MAX_PAGE,max_members=8)
        check(set(z.namelist())=={'graph-pack.zip','run-evidence.json'},'unexpected graph artifact members')
        dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(z.read('graph-pack.zip'))
    return verify_pack(dest,pointer)
def from_cache(old):
    p=WORK/'cache-bundle/graph-pack.zip'
    if not p.is_file():return None
    try:verify_pack(p,old);return p
    except (SystemExit,ValueError,KeyError,zipfile.BadZipFile,OSError) as e:
        print('EXACT_CACHE_REJECTED: '+str(e)[:220]);return None
def from_artifact(meta,old):
    outer=WORK/'prior-artifact.zip';p=WORK/'verified-prior/graph-pack.zip'
    fetch_artifact(meta,outer);unpack_outer(outer,p,old);return p
def rescue(old):
    # Exceptional ref exists only after OWNER-authorized closed Drive connector recovery.
    h=ref(RECOVERY,optional=True)
    if h is None:return None
    m=json.loads(content_at('recovery.json',h))
    if m.get('repository')!=REPO or m.get('role')!='PUBLIC' or m.get('bundle_sha256')!=old['bundle_sha256'] or m.get('corpus_digest')!=old['corpus_digest'] or m.get('tool_identity')!=old['tool_identity']:
        print('RECOVERY_REF_NOT_FOR_CURRENT_GRAPH');return None
    check(m.get('schema')=='efhc-graphify-public-rescue' and m.get('schema_version')==1 and m.get('kind') in ('graph_pack','actions_artifact_zip') and sha64(m.get('archive_sha256')),'invalid rescue manifest')
    chunks=m.get('chunks',[]);check(isinstance(chunks,list) and 0<len(chunks)<=64,'invalid rescue chunk count')
    subprocess.run(['git','fetch','--no-tags','origin',RECOVERY+':refs/remotes/origin/graphify-public-recovery'],check=True)
    fetched=git('rev-parse','refs/remotes/origin/graphify-public-recovery').decode().strip();check(fetched==h,'recovery ref moved')
    w=WORK/'recovery-input.bin';total=0
    with w.open('wb') as f:
        for i,c in enumerate(chunks):
            name='pack/'+str(i).zfill(4)+'.bin'
            check(c.get('path')==name and 0<int(c.get('bytes',0))<=1048576,'invalid rescue chunk descriptor')
            b=git('show',h+':'+name);check(len(b)==c['bytes'],'rescue chunk length mismatch')
            total+=len(b);check(total<=MAX_PACK*2,'rescue transfer size bound');f.write(b)
    check(digest(w.read_bytes())==m['archive_sha256'],'Drive rescue bytes mismatch')
    p=WORK/'verified-rescue/graph-pack.zip';p.parent.mkdir(parents=True,exist_ok=True)
    if m['kind']=='graph_pack':shutil.copy2(w,p);verify_pack(p,old)
    else:unpack_outer(w,p,old)
    return p
def prepare():
    s=state();old=s['old'];mode=s['mode'];prior=None
    if mode in ('BUILD','RECOVER_EXPIRED') and old and old['tool_identity']==s['cur']['tool_identity']:
        prior=from_cache(old)
        if prior:s['recovery_source']='GITHUB_ACTIONS_EXACT_CACHE'
        elif s['old_live']:
            prior=from_artifact(s['old_live'],old);s['recovery_source']='SAME_REPO_ARTIFACT'
    if mode=='REFRESH_EXPIRY':
        prior=from_artifact(s['old_live'],old);s['recovery_source']='SAME_REPO_ARTIFACT_TTL_REFRESH'
    if mode=='RECOVER_EXPIRED' and not prior:
        prior=rescue(old)
        if prior:s['recovery_source']='OWNER_DRIVE_RESCUE_VERIFIED'
        else:
            req={k:old[k] for k in ('bundle_sha256','corpus_digest','tool_identity','graph_sha256')}
            req.update(source_sha=s['cur']['source_sha'],previous_artifact=old['artifact'],cache_key=old['cache_key'],drive_backup_key=old['bundle_sha256'])
            jsout('GRAPHIFY_RECOVERY_REQUIRED',req)
            if os.environ.get('GRAPHIFY_REBUILD_CONFIRMED')=='true' and os.environ['GITHUB_EVENT_NAME']=='workflow_dispatch':
                mode='BUILD';s['fallback']='OWNER_CONFIRMED_CACHE_AND_DRIVE_BOTH_UNAVAILABLE'
            else:fail('RECOVERY_REQUIRED: no extraction; verify private Drive backup or explicitly approve rebuild')
    if prior:s['prior_pack']=str(prior)
    s['mode']=mode;put(s)
    out('extract',mode=='BUILD')
    jsout('GRAPHIFY_PREPARE',{'mode':mode,'prior_verified':bool(prior),'recovery_source':s.get('recovery_source')})
def wheelhouse():
    # This step is executed only when extraction is necessary. No source is sent to PyPI.
    s=state();w=WORK/'wheels';w.mkdir(exist_ok=True)
    lock=WORK/'requirements.offline.lock';lock.write_bytes(lock_bytes())
    old=s.get('old') or {};cand=old.get('wheelhouse_artifact') or POL['wheelhouse_bootstrap']
    d=cand.get('sha256') or cand.get('digest')
    meta=artifact_meta(cand['id'],d,prefix='graphify-',optional=True) if isinstance(cand.get('id'),int) and sha64(d) else None
    if meta:
        zpath=WORK/'wheelhouse-artifact.zip';fetch_artifact(meta,zpath,max_size=64*1024*1024)
        with zipfile.ZipFile(zpath) as z:
            zip_safe(z,max_expanded=128*1024*1024,max_members=64)
            for n in z.namelist():
                check(len(PurePosixPath(n).parts)==1 and (n.endswith('.whl') or n in ('SHA256SUMS','requirements.offline.lock')),'unexpected wheel member');(w/n).write_bytes(z.read(n))
        check((w/'requirements.offline.lock').is_file() and digest((w/'requirements.offline.lock').read_bytes())==POL['lock_sha256'],'wheelhouse lock mismatch')
        sums={}
        for line in (w/'SHA256SUMS').read_text().splitlines():
            h,n=line.split(maxsplit=1);n=n.lstrip('*');check(sha64(h) and len(PurePosixPath(n).parts)==1 and safe_name(n) and n not in sums,'wheelhouse checksum format');sums[n]=h
        check(set(sums)=={p.name for p in w.iterdir()}-{'SHA256SUMS'},'wheelhouse checksum set mismatch')
        check(all(digest((w/n).read_bytes())==h for n,h in sums.items()),'wheelhouse manifest mismatch')
        upload=False
    else:
        # Official files only, fixed hashes required. No live dependency resolver drift.
        subprocess.run([sys.executable,'-m','pip','--isolated','--disable-pip-version-check','download','--index-url','https://pypi.org/simple','--only-binary=:all:','--require-hashes','--dest',str(w),'-r',str(lock)],check=True)
        shutil.copy2(lock,w/'requirements.offline.lock')
        (w/'SHA256SUMS').write_text(''.join(digest(p.read_bytes())+'  '+p.name+'\n' for p in sorted(w.iterdir()) if p.is_file()))
        upload=True
    from pip._vendor.packaging.tags import sys_tags
    from pip._vendor.packaging.utils import parse_wheel_filename
    import platform,sysconfig
    tags=set(sys_tags());wheels=list(w.glob('*.whl'))
    check(sys.version_info[:2]==(3,12) and platform.machine()=='x86_64' and len(wheels)==31,'wheel platform/count mismatch')
    check(all(tags&parse_wheel_filename(x.name)[3] for x in wheels),'wheel ABI mismatch')
    check(digest((w/'graphifyy-0.9.132-py3-none-any.whl').read_bytes())==POL['graphify_wheel_sha256'],'official Graphify wheel mismatch')
    ven=WORK/'venv';subprocess.run([sys.executable,'-m','venv',str(ven)],check=True)
    t=time.perf_counter()
    subprocess.run([str(ven/'bin/python'),'-m','pip','--isolated','--disable-pip-version-check','install','--no-index','--only-binary=:all:','--require-hashes','--find-links',str(w),'-r',str(lock)],check=True)
    subprocess.run([str(ven/'bin/python'),'-m','pip','check'],check=True)
    check(subprocess.check_output([str(ven/'bin/python'),'-c','import importlib.metadata as m;print(m.version("graphifyy"))']).decode().strip()==POL['graphify_version'],'Graphify installed version mismatch')
    s.update(wheelhouse_artifact=meta,wheelhouse_upload=upload,wheelhouse_install_s=time.perf_counter()-t);put(s);out('upload_wheels',upload)
def materialize(cur,corpus):
    f=cur['files'];pipe=subprocess.Popen(['git','cat-file','--batch'],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    total=0
    for p,x in sorted(f.items()):
        pipe.stdin.write((x['oid']+'\n').encode());pipe.stdin.flush();h=pipe.stdout.readline().decode().split()
        check(h[:2]==[x['oid'],'blob'],'Git object mismatch');n=int(h[2]);check(n<=MAX_EXPANDED,'source blob too large')
        b=pipe.stdout.read(n);check(pipe.stdout.read(1)==b'\n' and hashlib.sha1(b'blob '+str(n).encode()+b'\0'+b).hexdigest()==x['oid'],'source Git blob hash mismatch')
        x.update(md5=hashlib.md5(b).hexdigest(),sha256=digest(b),bytes=n);dest=corpus/p;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(b);total+=n
    pipe.stdin.close();check(pipe.wait()==0,'cat-file failed');cur['bytes']=total
def rel(x,corpus):
    p=Path(str(x))
    if p.is_absolute():
        try:return p.relative_to(corpus).as_posix()
        except ValueError:return str(p)
    return p.as_posix().removeprefix('./')
def qualify(g,m,cur,previous,corpus):
    f=cur['files'];tracked=cur['all_tracked'];stamp={rel(k,corpus):v for k,v in m.items() if isinstance(v,dict)}
    sources={rel(x['source_file'],corpus) for x in g.get('nodes',[]) if x.get('source_file')}
    missing=sorted(set(f)-set(stamp));bad=sorted(k for k in set(stamp)&set(f) if stamp[k].get('ast_hash')!=f[k]['md5'])
    removed=set(previous['all_tracked'])-set(tracked) if previous else set()
    stale=sorted((sources|set(stamp))&removed);excluded=sorted((sources-set(f))&set(tracked));unresolved=sorted(sources-set(tracked))
    return {'valid':not missing and not bad and not stale and bool(g.get('nodes')),'selected':len(f),'exact_ast_hashes':len(set(f)&set(stamp))-len(bad),'intentional_empty_ast':sum(bool(stamp[k].get('ast_empty')) for k in set(f)&set(stamp)),'source_backed_files':len(sources&set(f)),'missing':len(missing),'mismatch':len(bad),'stale_removed':len(stale),'missing_examples':missing[:10],'mismatch_examples':bad[:10],'stale_examples':stale[:10],'tracked_excluded_references':len(excluded),'external_or_unresolved_references':len(unresolved),'external_examples':unresolved[:10]}
def graph_run(corpus,stage,cur,previous,seed=None):
    stage.mkdir(parents=True,exist_ok=False)
    if seed and (seed/'cache/ast').is_dir():shutil.copytree(seed/'cache/ast',stage/'graphify-out/cache/ast')
    ven=WORK/'venv';home=WORK/'isolated-home';cache=WORK/'isolated-cache';home.mkdir(exist_ok=True);cache.mkdir(exist_ok=True)
    audit=stage/'network-events.jsonl'
    env={'PATH':str(ven/'bin')+':/usr/bin:/bin','HOME':str(home),'XDG_CACHE_HOME':str(cache),'LANG':'C.UTF-8','PYTHONNOUSERSITE':'1','PYTHONPATH':str(TOOL/'offline_guard'),'GRAPHIFY_QUERY_LOG_DISABLE':'1','GRAPHIFY_OFFLINE_AUDIT':str(audit)}
    t=time.perf_counter();log=stage/'extract.log';stats=stage/'time.txt'
    with log.open('w') as fh:
        p=subprocess.run(['/usr/bin/time','-f','%e %U %S %M','-o',str(stats),str(ven/'bin/graphify'),'extract',str(corpus),'--out',str(stage),'--code-only','--max-workers',str(POL['max_workers']),'--no-gitignore'],cwd=corpus,env=env,stdout=fh,stderr=subprocess.STDOUT)
    nums=[float(x) for x in stats.read_text().splitlines()[-1].split()]
    rec={'exit':p.returncode,'wall_s':time.perf_counter()-t,'cpu_user_s':nums[1],'cpu_system_s':nums[2],'peak_rss_kib':int(nums[3]),'ast_cache_seeded':bool(seed),'network_attempts':len(audit.read_text().splitlines()) if audit.exists() else 0}
    check(rec['network_attempts']==0,'Graphify attempted external network; no promotion')
    d=stage/'graphify-out'
    if p.returncode!=0 or not (d/'graph.json').is_file() or not (d/'manifest.json').is_file():
        rec['failure_tail']=log.read_text(errors='replace')[-1000:];return rec,None,None,None
    g=load(d/'graph.json');m=load(d/'manifest.json');rec['qualification']=qualify(g,m,cur,previous,corpus)
    rec.update(nodes=len(g.get('nodes',[])),links=len(g.get('links',g.get('edges',[]))),graph_bytes=(d/'graph.json').stat().st_size,cache_bytes=sum(x.stat().st_size for x in (d/'cache').rglob('*') if x.is_file()))
    return rec,d,g,m
def payload_text(v,max_chars=512):
    s=str(v) if v is not None else ''
    return s[:max_chars]
def node_id(x):
    v=x.get('id') if isinstance(x,dict) else x;s=str(v if v is not None else '')
    check(0<len(s)<=1024,'oversize/empty graph node id');return s
def build_index(graph,cur,corpus,index,manifest):
    # Repository files and symbols are addressable by two SHA256 hex digits.
    selected=cur['files'];stamp={rel(k,corpus):v for k,v in manifest.items() if isinstance(v,dict)}
    groups={'files':collections.defaultdict(list),'symbols':collections.defaultdict(list)}
    def add(kind,key,record):
        bucket=digest(key.encode())[:POL['query_bucket_prefix_hex_chars']]
        row={'key':key,**record};check(len(canon(row))<MAX_PAGE//2,'single query record too large')
        groups[kind][bucket].append(row)
    nodes=graph.get('nodes',[]);nmap={node_id(n):n for n in nodes};backed={}
    nodes_per_file=collections.defaultdict(list);neighbors_per_file=collections.defaultdict(dict);symbol_omitted=0
    for n in nodes:
        p=rel(n.get('source_file') or '',corpus)
        if p not in selected:continue
        nid=node_id(n);backed[nid]=p;raw=str(n.get('label') or '')
        data={'kind':'node','id':nid,'label':payload_text(raw,160),'location':payload_text(n.get('source_location'),160),'node_type':payload_text(n.get('type') or n.get('file_type'),64)}
        if len(raw)>160:data['label_truncated']=True
        nodes_per_file[p].append(data)
        key=unicodedata.normalize('NFKC',raw).lower().strip()
        if key and len(key.encode())<=1024:
            add('symbols',key,{'kind':'symbol','id':nid,'label':payload_text(raw,160),'path':p,'location':data['location']})
        else:symbol_omitted+=1
    for e in graph.get('links',graph.get('edges',[])):
        a=node_id(e.get('source'));b=node_id(e.get('target'));paths={backed.get(a),backed.get(b)}-{None}
        for p in paths:
            other=b if backed.get(a)==p else a;nn=nmap.get(other,{})
            other_path=rel(nn.get('source_file') or '',corpus)
            if Path(other_path).is_absolute():other_path='EXTERNAL_OR_UNRESOLVED_PATH'
            other_path=payload_text(other_path,220)
            key=(other_path,other in backed)
            sample={'source':a,'target':b,'relation':payload_text(e.get('relation') or e.get('type'),80),'confidence':payload_text(e.get('confidence'),32),'confidence_score':payload_text(e.get('confidence_score'),24)}
            q=neighbors_per_file[p].setdefault(key,{'kind':'neighbor','other_path':other_path,'other_source_backed':other in backed,'relations':0,'outgoing':0,'incoming':0,'extracted':0,'inferred':0,'other_confidence':0,'example':sample})
            q['relations']+=1;q['outgoing']+=int(backed.get(a)==p);q['incoming']+=int(backed.get(b)==p)
            conf=sample['confidence'].upper()
            q['extracted']+=int(conf=='EXTRACTED');q['inferred']+=int(conf=='INFERRED');q['other_confidence']+=int(conf not in ('EXTRACTED','INFERRED'))
            if (0 if conf=='EXTRACTED' else 1,canon(sample)) < (0 if q['example']['confidence'].upper()=='EXTRACTED' else 1,canon(q['example'])):q['example']=sample
    # Small durable query index: every selected file and addressable symbol is covered.
    # Aggregate file-to-file relation evidence; only a single representative edge per neighbor.
    truncated_files=0
    for p in sorted(selected):
        ns=sorted(nodes_per_file[p],key=lambda n:n['id']);es=sorted(neighbors_per_file[p].values(),key=lambda e:(0 if e['extracted'] else 1,-e['relations'],e['other_path'],canon(e['example'])))
        ncap=POL['query_nodes_per_file'];ecap=POL['query_relations_per_file']
        truncated=len(ns)>ncap or len(es)>ecap
        truncated_files+=int(truncated)
        add('files',p,{'kind':'file','blob_sha':selected[p]['oid'],'ast_empty':bool(stamp[p].get('ast_empty')),'nodes_total':len(ns),'nodes_returned':min(len(ns),ncap),'relations_total':sum(e['relations'] for e in es),'relations_in_returned_groups':sum(e['relations'] for e in es[:ecap]),'neighbor_groups_total':len(es),'neighbor_groups_returned':min(len(es),ecap),'truncated':truncated})
        for n in ns[:ncap]:add('files',p,n)
        for e in es[:ecap]:add('files',p,e)
    root={'schema':'efhc-graphify-query-index','schema_version':1,'corpus_digest':cur['corpus_digest'],'tool_identity':cur['tool_identity'],'bucket_prefix_hex_chars':POL['query_bucket_prefix_hex_chars'],'max_bytes':MAX_PAGE,'sampling':{'nodes_per_file':POL['query_nodes_per_file'],'neighbor_groups_per_file':POL['query_relations_per_file'],'neighbor_edges':'aggregated counts and one representative; not full graph','truncated_files':truncated_files,'omitted_unaddressable_symbol_nodes':symbol_omitted},'kinds':{}}
    for kind,buckets in groups.items():
        root['kinds'][kind]={}
        for bucket,records in sorted(buckets.items()):
            records.sort(key=lambda r:(r['key'],canon(r)));d=index/kind/bucket;d.mkdir(parents=True,exist_ok=True)
            pages=[];batch=[];size=80
            def flush():
                if not batch:return
                name='page-'+str(len(pages)).zfill(4)+'.json';p=d/name;save(p,{'records':batch})
                check(p.stat().st_size<=MAX_PAGE,'query page bound exceeded')
                pages.append({'name':name,'min':batch[0]['key'],'max':batch[-1]['key'],'sha256':digest(p.read_bytes()),'bytes':p.stat().st_size,'records':len(batch)})
            for row in records:
                n=len(canon(row))+1
                if size+n>MAX_PAGE-128 and batch:flush();batch=[];size=80
                batch.append(row);size+=n
            flush();meta=d/'meta.json';save(meta,{'pages':pages})
            check(meta.stat().st_size<=MAX_PAGE,'query bucket metadata too large')
            root['kinds'][kind][bucket]={'meta_sha256':digest(meta.read_bytes()),'bytes':meta.stat().st_size}
    p=index/'root.json';save(p,root);check(p.stat().st_size<=MAX_PAGE,'query root metadata too large')
    check(sum(f.stat().st_size for f in index.rglob('*.json'))<=POL['query_index_max_bytes'],'query index total exceeds policy; no promotion')
    return digest(p.read_bytes())
def make_pack(stage,d,cur,g,m,rec):
    data=WORK/'pack-data';data.mkdir(exist_ok=False)
    for n in ('graph.json','manifest.json'):shutil.copy2(d/n,data/n)
    if (d/'cache').is_dir():shutil.copytree(d/'cache',data/'cache')
    save(data/'corpus.json',cur);save(data/'metrics.json',rec)
    index=data/'index';index_hash=build_index(g,cur,WORK/'corpus',index,m)
    ident={'repository':REPO,'role':'PUBLIC','corpus_digest':cur['corpus_digest'],'tool_identity':cur['tool_identity'],'graph_source_sha':cur['source_sha'],'graph_source_tree':cur['source_tree'],'graph_sha256':digest((data/'graph.json').read_bytes()),'manifest_sha256':digest((data/'manifest.json').read_bytes()),'index_root_sha256':index_hash}
    save(data/'identity.json',ident)
    paths={p.relative_to(data).as_posix():p for p in data.rglob('*') if p.is_file()}
    check(all(safe_name(n) and not p.is_symlink() for n,p in paths.items()),'unsafe pack generated path')
    check(sum(p.stat().st_size for p in paths.values())<=MAX_EXPANDED,'pack expanded size cap')
    files={n:{'bytes':p.stat().st_size,'sha256':digest(p.read_bytes())} for n,p in paths.items()}
    pack=WORK/'new-graph-pack.zip'
    with zipfile.ZipFile(pack,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for n,p in sorted(paths.items()):
            zi=zipfile.ZipInfo(n,date_time=(1980,1,1,0,0,0));zi.compress_type=zipfile.ZIP_DEFLATED;z.writestr(zi,p.read_bytes(),compresslevel=6)
        zi=zipfile.ZipInfo('pack-files.json',date_time=(1980,1,1,0,0,0));zi.compress_type=zipfile.ZIP_DEFLATED;z.writestr(zi,canon(files),compresslevel=6)
    verify_pack(pack)
    return pack,ident
def extract():
    s=state();cur=s['cur'];mode=s['mode'];prior=None;previous=None
    if mode=='BUILD':
        corpus=WORK/'corpus';corpus.mkdir(exist_ok=False);materialize(cur,corpus)
        seed=None;seed_reason='no verified prior matching corpus policy'
        if s.get('prior_pack'):
            prior=WORK/'verified-prior-data';verify_pack(Path(s['prior_pack']),s['old'],extract=prior);previous=load(prior/'corpus.json')
            changed=set(k for k in set(cur['files'])|set(previous['files']) if cur['files'].get(k,{}).get('oid')!=previous['files'].get(k,{}).get('oid'))
            # A path addition/deletion or resolver/config change can affect otherwise unchanged import resolution.
            def resolution(p):
                v=PurePosixPath(p)
                return v.suffix.lower() in ('.json','.yaml','.yml','.toml') or v.name.startswith(('tsconfig','jsconfig'))
            if set(cur['files'])==set(previous['files']) and not any(resolution(p) for p in changed):
                seed=prior;seed_reason='same path set, same policy, unchanged resolution config; verified AST cache only'
            else:seed_reason='path set or resolver inputs changed; no AST cache reused'
        rec,d,g,m=graph_run(corpus,WORK/'stage-1',cur,previous,seed)
        s['invocations']+=1;attempts=[rec]
        if (d is None or not rec['qualification']['valid']) and seed is not None:
            rec,d,g,m=graph_run(corpus,WORK/'stage-2-clean',cur,previous,None);s['invocations']+=1;attempts.append(rec)
        check(d is not None and rec['qualification']['valid'],'graph extraction or exact qualification failed; old pointer retained')
        result={'method':'FRESH_GRAPH_ASSEMBLY','cache_policy':seed_reason,'attempts':attempts,'source_sha':cur['source_sha'],'corpus_digest':cur['corpus_digest']}
        pack,ident=make_pack(d,d,cur,g,m,result);s['result']=result;s['cur']=cur
    elif mode in ('RECOVER_EXPIRED','REFRESH_EXPIRY'):
        pack=Path(s['prior_pack']);ident=verify_pack(pack,s['old']);s['result']={'method':'REPUBLISH_VERIFIED_SAME_PACK','recovery_source':s['recovery_source'],'graphify_invocations':0}
    else:
        put(s);out('artifact_needed',False);out('cache_save',False);return
    sha=digest(pack.read_bytes());bundle={**ident,'bundle_sha256':sha};s['bundle']=bundle;s['pack']=str(pack)
    artifact=WORK/'graph-artifact';artifact.mkdir(exist_ok=False);shutil.copy2(pack,artifact/'graph-pack.zip')
    save(artifact/'run-evidence.json',{'mode':mode,'current_source_sha':cur['source_sha'],'current_tree':cur['source_tree'],'graph_identity':bundle,'graphify_invocations':s['invocations'],'result':s['result']})
    s['cache_save']=mode in ('BUILD','REFRESH_EXPIRY') or s.get('recovery_source')=='OWNER_DRIVE_RESCUE_VERIFIED'
    if s['cache_save']:
        saved=WORK/'cache-bundle';saved.mkdir(exist_ok=True);shutil.copy2(pack,saved/'graph-pack.zip')
    put(s)
    out('artifact_needed',True);out('cache_save',s['cache_save']);out('new_cache_key',cache_key(bundle))
def published_artifact(aid,d,prefix):
    check(str(aid).isdigit() and sha64(d.removeprefix('sha256:')),'upload output missing or invalid')
    for i in range(2):
        v=artifact_meta(int(aid),d.removeprefix('sha256:'),prefix=prefix,optional=True)
        if v:return v
        time.sleep(1)
    fail('new upload metadata unavailable; no pointer promotion')
def finish():
    s=state();mode=s['mode'];cur=s['cur'];old=s['old']
    if mode in ('STALE_SOURCE_SKIP','SCHEDULE_OUTDATED_SKIP','NOOP_EXACT'):
        out('promote',False);out('candidate','');jsout('GRAPHIFY_RECONCILED',{'mode':mode,'source_sha':cur['source_sha'],'gate_s':s['gate_s'],'graphify_invocations':0});return
    if mode=='NOOP_ALIAS':
        ident={k:old[k] for k in ('corpus_digest','tool_identity','graph_source_sha','graph_source_tree','graph_sha256','manifest_sha256','index_root_sha256','bundle_sha256')}
        art=artifact_meta(old['artifact']['id'],old['artifact']['sha256'])
        wheel=old.get('wheelhouse_artifact')
    else:
        ident=s['bundle'];art=published_artifact(os.environ['GRAPH_ARTIFACT_ID'],os.environ['GRAPH_ARTIFACT_DIGEST'],ART_PREFIX)
        if s.get('wheelhouse_upload'):
            wheel=published_artifact(os.environ['WHEEL_ARTIFACT_ID'],os.environ['WHEEL_ARTIFACT_DIGEST'],'graphify-wheels-')
        else:wheel=s.get('wheelhouse_artifact') or (old or {}).get('wheelhouse_artifact')
    p={'schema':SCHEMA,'schema_version':1,'repository':REPO,'role':'PUBLIC','source_sha':cur['source_sha'],'source_tree':cur['source_tree'],**ident,'tool_components':cur['tool_components'],'graphify_version':POL['graphify_version'],'artifact':art,'wheelhouse_artifact':wheel,'generation_mode':mode,'run_id':os.environ['GITHUB_RUN_ID'],'expected_index_ref':s['expected_index_ref'],'published_at_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'gate_wall_s':s['gate_s'],'graphify_invocations':s['invocations']}
    p['cache_key']=cache_key(p);pointer_valid(p);save(WORK/'candidate.json',p)
    out('candidate',canon(p).decode());out('promote',True)
    jsout('GRAPHIFY_CANDIDATE',{'mode':mode,'source_sha':p['source_sha'],'graph_source_sha':p['graph_source_sha'],'artifact':art,'bundle_sha256':p['bundle_sha256'],'graphify_invocations':s['invocations']})
def promote():
    WORK.mkdir(exist_ok=True)
    p=pointer_valid(json.loads(os.environ['GRAPHIFY_CANDIDATE']))
    cur=selection();check(all(cur[k]==p[k] for k in ('source_sha','source_tree','corpus_digest','tool_identity')),'promotion source identity mismatch')
    if ref(SOURCE_REF)!=p['source_sha']:
        jsout('GRAPHIFY_STALE_SOURCE_NOT_PROMOTED',{'candidate':p['source_sha']});return
    expected=p['expected_index_ref'];check(ref(DERIVED,optional=True)==expected,'derived ref changed; no promotion')
    meta=artifact_meta(p['artifact']['id'],p['artifact']['sha256'])
    stage=Path(tempfile.mkdtemp(prefix='graphify-publish-'))
    subprocess.run(['git','init','--quiet',str(stage)],check=True)
    subprocess.run(['git','remote','add','origin','https://github.com/'+REPO+'.git'],cwd=stage,check=True)
    if expected:
        subprocess.run(['git','fetch','--no-tags','origin',DERIVED+':refs/remotes/origin/graphify-public-index'],cwd=stage,check=True)
        check(git('rev-parse','refs/remotes/origin/graphify-public-index',cwd=stage).decode().strip()==expected,'fetched derived ref moved')
        subprocess.run(['git','checkout','--quiet','--detach',expected],cwd=stage,check=True)
    else:subprocess.run(['git','checkout','--quiet','--orphan','graphify-index'],cwd=stage,check=True)
    if p['generation_mode']=='NOOP_ALIAS':
        check(expected and digest((stage/'index/root.json').read_bytes())==p['index_root_sha256'],'alias index root hash mismatch')
    else:
        outer=WORK/'promote-artifact.zip';pack=WORK/'promote-pack.zip';WORK.mkdir(exist_ok=True)
        fetch_artifact(meta,outer);unpack_outer(outer,pack,p)
        unpacked=WORK/'promotion-unpacked';verify_pack(pack,p,extract=unpacked)
        if (stage/'index').exists():shutil.rmtree(stage/'index')
        shutil.copytree(unpacked/'index',stage/'index')
        check(digest((stage/'index/root.json').read_bytes())==p['index_root_sha256'],'promotion index hash mismatch')
    # Only bounded JSON query index and pointer may enter the durable derived ref.
    check(all(f.is_file() and f.suffix=='.json' and f.stat().st_size<=MAX_PAGE and not f.is_symlink() for f in (stage/'index').rglob('*') if f.is_file()),'invalid index member')
    p.pop('expected_index_ref',None);save(stage/'current.json',p)
    subprocess.run(['git','add','-A','--','current.json','index'],cwd=stage,check=True)
    subprocess.run(['git','-c','user.name=github-actions[bot]','-c','user.email=41898282+github-actions[bot]@users.noreply.github.com','commit','--quiet','-m','chore(graphify): update PUBLIC derived index'],cwd=stage,check=True)
    tracked=git('ls-files','-z',cwd=stage).split(b'\0')
    check(all(n==b'current.json' or n.startswith(b'index/') for n in tracked if n),'derived ref contains non-index data')
    # Final independent remote checks, then a non-force fast-forward/new-ref push.
    # A reader must still compare source_sha to live main, covering the unavoidable two-ref race window.
    if ref(SOURCE_REF)!=p['source_sha']:
        jsout('GRAPHIFY_STALE_SOURCE_NOT_PROMOTED',{'candidate':p['source_sha']});return
    check(ref(DERIVED,optional=True)==expected,'derived ref changed; no promotion')
    ask=WORK/'git-askpass.sh';ask.write_text('#!/bin/sh\ncase "$1" in *Username*) printf "%s\\n" x-access-token;; *) printf "%s\\n" "$GH_TOKEN";; esac\n');ask.chmod(0o700)
    env={k:v for k,v in os.environ.items() if k not in ('GIT_TRACE','GIT_CURL_VERBOSE')}
    env.update(GIT_ASKPASS=str(ask),GIT_TERMINAL_PROMPT='0')
    try:subprocess.run(['git','push','origin','HEAD:'+DERIVED],cwd=stage,env=env,check=True)
    finally:ask.unlink(missing_ok=True)
    jsout('GRAPHIFY_POINTER_PROMOTED',{'source_sha':p['source_sha'],'derived_ref':DERIVED,'derived_commit':git('rev-parse','HEAD',cwd=stage).decode().strip(),'pack_sha256':p['bundle_sha256'],'artifact_id':p['artifact']['id']})
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('command',choices=('gate','prepare','wheelhouse','extract','finish','promote'));a=p.parse_args()
    globals()[a.command]()
