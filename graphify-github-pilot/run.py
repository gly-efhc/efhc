#!/usr/bin/env python3
"""One isolated GitHub runner pilot: exact tracked code, no source execution or provider calls."""
from __future__ import annotations
import hashlib, json, os, pathlib, shutil, subprocess, time, collections
from pathlib import Path
ROOT=Path.cwd()
BASE=os.environ['SOURCE_PARENT']; TARGET=os.environ['SOURCE_SHA']; EXPECT_TREE=os.environ['SOURCE_TREE']
WORK=ROOT/'pilot-work'; CORPUS=WORK/'corpus'; OUTPUT=ROOT/'pilot-artifact'; TOOL=Path(os.environ['GRAPHIFY_VENV'])/'bin/graphify'
EXT={'.py','.ts','.tsx','.mts','.cts','.js','.jsx','.mjs','.cjs','.css','.sql','.sh','.bash','.json','.yaml','.yml','.sol'}
DENY={'.git','node_modules','graphify-out','venv','.venv','dist','build','__pycache__'}
def sha(b):return hashlib.sha256(b).hexdigest()
def write(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,sort_keys=True,indent=2)+'\n')
def git(*args):return subprocess.check_output(['git',*args])
def corpus(ref):
    obj=git('ls-tree','-r','-z',ref).split(b'\0'); files={}; all_tracked={}; skipped=collections.Counter()
    for ent in obj:
        if not ent:continue
        hdr,name=ent.split(b'\t',1);mode,kind,oid=hdr.decode().split(' ');p=name.decode();rel=pathlib.PurePosixPath(p)
        all_tracked[p]={'oid':oid,'kind':kind,'mode':mode}
        if kind!='blob' or mode not in ('100644','100755'):skipped['non_regular_blob']+=1;continue
        if rel.is_absolute() or '..' in rel.parts or any(x.startswith('.') or x in DENY for x in rel.parts) or rel.suffix.lower() not in EXT or rel.name.endswith('.min.js') or rel.name in ('package-lock.json','npm-shrinkwrap.json','yarn.lock','pnpm-lock.yaml'):
            skipped['not_selected_code']+=1;continue
        files[p]={'oid':oid}
    pipe=subprocess.Popen(['git','cat-file','--batch'],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    total=0
    for name,meta in sorted(files.items()):
        pipe.stdin.write((meta['oid']+'\n').encode());pipe.stdin.flush()
        header=pipe.stdout.readline().decode().split();assert header[:2]==[meta['oid'],'blob']
        n=int(header[2]);b=pipe.stdout.read(n);assert pipe.stdout.read(1)==b'\n'
        assert hashlib.sha1(b'blob '+str(n).encode()+b'\0'+b).hexdigest()==meta['oid']
        meta.update(sha256=sha(b),md5=hashlib.md5(b).hexdigest(),bytes=n)
        p=CORPUS/name;p.parent.mkdir(parents=True,exist_ok=True)
        if not p.is_file() or sha(p.read_bytes())!=meta['sha256']:p.write_bytes(b)
        total+=n
    pipe.stdin.close();assert pipe.wait()==0
    for f in CORPUS.rglob('*'):
        if f.is_file() and f.relative_to(CORPUS).as_posix() not in files:f.unlink()
    digest=sha(json.dumps({k:v['oid'] for k,v in sorted(files.items())},separators=(',',':')).encode())
    return {'commit':ref,'tree':git('rev-parse',ref+'^{tree}').decode().strip(),'files':files,'digest':digest,'bytes':total,'selected':len(files),'all_tracked':all_tracked,'skipped':dict(skipped)}
def run_graph(dest,tag):
    dest.mkdir(parents=True,exist_ok=True)
    stats=WORK/(tag+'.time');log=WORK/(tag+'.text')
    env={'PATH':str(TOOL.parent)+':/usr/bin:/bin','HOME':str(WORK/'isolated-home'),'XDG_CACHE_HOME':str(WORK/'isolated-cache'),'LANG':'C.UTF-8','PYTHONNOUSERSITE':'1','PYTHONPATH':str(ROOT/'graphify-github-pilot/offline_guard'),'GRAPHIFY_QUERY_LOG_DISABLE':'1','GRAPHIFY_OFFLINE_AUDIT':str(WORK/'network-events.jsonl')}
    for p in (WORK/'isolated-home',WORK/'isolated-cache'):p.mkdir(exist_ok=True)
    t=time.perf_counter()
    with log.open('w') as f:
        r=subprocess.run(['/usr/bin/time','-f','%e %U %S %M','-o',str(stats),str(TOOL),'extract',str(CORPUS),'--out',str(dest),'--code-only','--max-workers','2','--no-gitignore'],env=env,cwd=CORPUS,stdout=f,stderr=subprocess.STDOUT)
    m=[float(x) for x in stats.read_text().strip().splitlines()[-1].split()]
    out=dest/'graphify-out'
    rec={'mode':tag,'exit':r.returncode,'wall_s':time.perf_counter()-t,'cpu_user_s':m[1],'cpu_system_s':m[2],'peak_rss_kib':int(m[3]),'log_bytes':log.stat().st_size}
    if r.returncode!=0:
        rec['error_tail']=log.read_text(errors='replace')[-1200:];return rec,None,None
    g=out/'graph.json';mp=out/'manifest.json';assert g.is_file() and mp.is_file()
    graph=json.loads(g.read_text());manifest=json.loads(mp.read_text())
    rec.update(graph_sha256=sha(g.read_bytes()),manifest_sha256=sha(mp.read_bytes()),graph_bytes=g.stat().st_size,manifest_bytes=mp.stat().st_size,nodes=len(graph.get('nodes',[])),links=len(graph.get('links',graph.get('edges',[]))),cache_bytes=sum(x.stat().st_size for x in (out/'cache').rglob('*') if x.is_file()))
    return rec,graph,manifest
def rel(x):
    p=Path(str(x))
    if p.is_absolute():
        try:return p.relative_to(CORPUS).as_posix()
        except ValueError:return str(p)
    return p.as_posix().removeprefix('./')
def qualify(graph,manifest,cohort,previous=None):
    f=cohort['files'];tracked=cohort['all_tracked'];stamped={rel(k):v for k,v in manifest.items() if isinstance(v,dict)}
    source_paths={rel(x.get('source_file')) for x in graph.get('nodes',[]) if x.get('source_file')}
    missing=sorted(set(f)-set(stamped))
    mismatched=[k for k in set(stamped)&set(f) if stamped[k].get('ast_hash')!=f[k]['md5']]
    stale_removed=set(previous['all_tracked'])-set(tracked) if previous else set()
    stale=sorted((source_paths|set(stamped))&stale_removed)
    # Graphify references may name packages and tracked but deliberately excluded data files.
    # Never mark these as verified source-backed AST or count them toward graph coverage.
    excluded=sorted((source_paths-set(f))&set(tracked))
    unresolved=sorted(source_paths-set(tracked))
    intentional_empty=sum(bool(stamped[k].get('ast_empty')) for k in set(stamped)&set(f))
    return {'source_paths_in_selected_corpus':len(source_paths&set(f)),'manifest_paths':len(set(stamped)&set(f)),'verified_ast_hashes':len(set(f)&set(stamped))-len(mismatched),'intentional_empty_ast':intentional_empty,'not_manifested':len(missing),'missing_examples':missing[:5],'manifest_hash_mismatches':len(mismatched),'mismatch_examples':mismatched[:5],'stale_removed_references':stale,'tracked_excluded_reference_count':len(excluded),'tracked_excluded_reference_examples':excluded[:5],'external_or_unresolved_reference_count':len(unresolved),'external_or_unresolved_examples':unresolved[:5],'valid':not missing and not mismatched and not stale and bool(graph.get('nodes'))}
def canonical(graph):
    # Compare identities and source-attributed relations, omitting layout/clustering and timestamp metadata.
    def n(x):
        return (str(x.get('id')),str(x.get('label')),rel(x.get('source_file') or ''),str(x.get('type') or x.get('file_type') or ''))
    def e(x):
        def id(v):return str(v.get('id')) if isinstance(v,dict) else str(v)
        return (id(x.get('source')),id(x.get('target')),str(x.get('relation') or x.get('type') or ''),str(x.get('confidence') or ''),str(x.get('confidence_score') or ''))
    return set(n(x) for x in graph.get('nodes',[])),set(e(x) for x in graph.get('links',graph.get('edges',[])))
def compact(graph,paths):
    nodes=graph.get('nodes',[]);links=graph.get('links',graph.get('edges',[]));nmap={str(x.get('id')):x for x in nodes}
    def node(n):return {k:n[k] for k in ('id','label','source_file','source_location','type','file_type') if k in n}
    out={}
    for p in paths:
        matches=[n for n in nodes if rel(n.get('source_file') or '')==p]
        chosen={str(x.get('id')) for x in matches[:30]}
        edges=[e for e in links if str(e.get('source')) in chosen or str(e.get('target')) in chosen]
        other={str(e.get('source')) for e in edges[:60]}|{str(e.get('target')) for e in edges[:60]}
        out[p]={'matched_nodes':len(matches),'incident_links_subset':len(edges),'truncated':len(matches)>30 or len(edges)>60,'nodes':[node(x) for x in matches[:30]],'adjacent_nodes':[node(nmap[x]) for x in sorted(other-chosen)[:60] if x in nmap],'links':[ {k:e[k] for k in ('source','target','relation','type','confidence','confidence_score') if k in e} for e in edges[:60]]}
    return out
WORK.mkdir(exist_ok=True);CORPUS.mkdir(exist_ok=True);OUTPUT.mkdir(exist_ok=True)
assert git('rev-parse',TARGET+'^{tree}').decode().strip()==EXPECT_TREE
assert git('rev-parse',TARGET+'^').decode().strip()==BASE
start=time.perf_counter();old=corpus(BASE);old_ms=time.perf_counter()-start
cold,oldg,oldm=run_graph(WORK/'base','COLD_PREDECESSOR')
assert cold['exit']==0,cold
oldval=qualify(oldg,oldm,old)
print('COLD_EVIDENCE='+json.dumps({'measurement':cold,'qualification':oldval},ensure_ascii=False),flush=True)
t=time.perf_counter();same=corpus(BASE)
same_hash=sha((WORK/'base/graphify-out/graph.json').read_bytes())
noop=(old['digest']==same['digest'] and same_hash==cold['graph_sha256'] and sha((WORK/'base/graphify-out/manifest.json').read_bytes())==cold['manifest_sha256'] and oldval['valid'])
nooprec={'mode':'NOOP_UNCHANGED_VERIFIED','index_invocations':0,'wall_s':time.perf_counter()-t,'valid':noop}
assert noop,{'noop':nooprec,'qualification':oldval}
cur=corpus(TARGET)
changed=sorted(k for k in set(old['files'])|set(cur['files']) if old['files'].get(k,{}).get('oid')!=cur['files'].get(k,{}).get('oid'))
assert changed
# Isolate trial. Compare native incremental semantics to independent clean graph for the actual replacement.
incroot=WORK/'incremental';shutil.copytree(WORK/'base',incroot)
inc,ig,im=run_graph(incroot,'INCREMENTAL_TRIAL')
clean,cg,cm=run_graph(WORK/'clean','FULL_FRESH_CONTROL')
assert clean['exit']==0,clean
cv=qualify(cg,cm,cur,old);print('FRESH_EVIDENCE='+json.dumps({'measurement':clean,'qualification':cv},ensure_ascii=False),flush=True);assert cv['valid'],cv
iv=qualify(ig,im,cur,old) if ig is not None else None
cn,ce=canonical(cg)
if ig is not None:
    inn,ine=canonical(ig);comparison={'node_missing':len(cn-inn),'node_extra':len(inn-cn),'edge_missing':len(ce-ine),'edge_extra':len(ine-ce),'exact':cn==inn and ce==ine}
else:comparison={'exact':False}
# Replacement safety: only promote independent fresh graph in this experiment; never overwrite previous evidence.
audit=WORK/'network-events.jsonl';attempts=audit.read_text().splitlines() if audit.exists() else []
assert not attempts,{'blocked_network_attempts':len(attempts)}
for n in ('graph.json','manifest.json'):
    shutil.copy2(WORK/'clean/graphify-out'/n,OUTPUT/n)
write(OUTPUT/'corpus-manifest.json',cur)
write(OUTPUT/'query-sample.json',compact(cg,changed))
report={'status':'PASS_GITHUB_GRAPHIFY_PILOT','graphify_version':'0.9.132','source_commit':TARGET,'source_tree':EXPECT_TREE,'graph_file':'graph.json','graph_sha256':clean['graph_sha256'],'source_parent':BASE,'parent_tree':old['tree'],'corpus_sha256':cur['digest'],'source_coverage':{'selected_code_files':cur['selected'],'bytes':cur['bytes'],'skipped':cur['skipped'],'qualification':cv},'changed_paths':changed,'cold':cold,'cold_qualification':oldval,'prepare_predecessor_wall_s':old_ms,'no_op':nooprec,'incremental':inc,'incremental_qualification':iv,'fresh_control':clean,'native_incremental_comparison':comparison,'cache_promotion':'FULL_FRESH_CONTROL_ONLY','network_audit_attempts':len(attempts),'graphify_invocations':3,'manual_test_runs':0}
write(OUTPUT/'pilot-result.json',report)
print(json.dumps(report,ensure_ascii=False))
(OUTPUT/'SHA256SUMS').write_text(''.join(sha(p.read_bytes())+'  '+p.name+'\n' for p in sorted(OUTPUT.iterdir()) if p.is_file()))

