import {readFileSync} from 'node:fs';
import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {sourceRuntime} from '../helpers/source-runtime.mjs';
import {onlineManager,QueryObserver} from '@tanstack/react-query';
const A='0000000001',B='0000000002';
const storedUserKey=readFileSync(new URL('../../../frontend/src/lib/userDataCache.ts',import.meta.url),'utf8')
 .match(/const KEY = "([^"]+)"/)?.[1];
assert.ok(storedUserKey);
const r=()=>sourceRuntime({overrides:{'../hooks/useT':{useT:()=>key=>key},'../hooks/useInterfaceVariantSurface':{useInterfaceVariantSurface:group=>({variant:group+'-01',handlers:{},ref:null})},'../hooks/useDemoGenerationProjection':{useDemoGenerationProjection:()=>null}}});
for(const status of ['idle','loading','error','success'])test('Energy retains its full canonical structure with no data: '+status,()=>{
 const h=r(),Page=h.load('pages/index.tsx').default;
 const html=renderToStaticMarkup(React.createElement(Page,{snap:null,snapshotStatus:status,snapshotMode:'live'}));
 assert.match(html,/class="efhc-energy-stage"/);
 assert.match(html,/class="efhc-energy-progress-track"/);
 assert.match(html,/data-energy-chip-count="3"/);
 assert.doesNotMatch(html,/data-energy-state="(?:loading|recoverable-error)"/);
});
test('Energy active panel chip does not reveal an obsolete saved count before server confirmation',()=>{
 const h=r(),Page=h.load('pages/index.tsx').default;
 const snapshot=h.load('lib/browserFallback.ts').emptyOwnerSnapshot(A);
 snapshot.panels.active_count=9;
 const render=(props)=>renderToStaticMarkup(React.createElement(Page,{
   snap:snapshot,snapshotStatus:'success',snapshotMode:'live',...props,
 }));
 const chip=(markup)=>markup.split('data-energy-chip="active-panels"')[1]?.split('data-energy-chip=')[0]||'';
 assert.match(chip(render({})),/>—<\/strong>/,
   'old owner-scoped snapshot is not a verified current panel count');
 assert.match(chip(render({confirmedActivePanels:4})),/>4<\/strong>/,
   'independent server panels summary replaces stale cached count');
 assert.match(chip(render({confirmedActivePanels:0})),/>0<\/strong>/,
   'server confirmed zero overrides cached positive count');
 assert.match(chip(render({snapshotStatus:'success'})),/>—<\/strong>/,
   'a synthetic snapshot without server timestamp cannot claim a panel count');
 snapshot.meta.server_now_iso='2026-11-16T21:52:30Z';
 assert.match(chip(render({})),/>9<\/strong>/,
   'previously confirmed owner snapshot remains visible when summary route fails');
 assert.match(chip(render({confirmedActivePanels:0})),/>0<\/strong>/,
   'new independent server zero overrides older owner snapshot');
});

test('server correction is accepted immediately, even when lower than a local projection',()=>{
 const h=sourceRuntime();
 const {reconcileEnergyAnchor}=h.load('lib/energyProjection.ts');
 const a=reconcileEnergyAnchor({base_scaled:900n,base_client_ms:0},400n,1000);
 assert.equal(a.base_scaled,400n);assert.equal(a.base_client_ms,1000);
});
test('owner data persists across reload, while independent rejected updates retain it',async()=>{
 const h=sourceRuntime(),q=h.load('lib/queryClient.ts');
 assert.equal(typeof q.activateUserDataOwner,'function','explicit USER owner boundary is required');
 const c=q.createEfhcQueryClient();q.activateUserDataOwner(c,A,false);
 c.setQueryData(['panels',A,'summary'],{active_count:3});
 c.setQueryData(['referrals',A,'stats'],{active_referrals:4});
 await assert.rejects(c.fetchQuery({queryKey:['panels',A,'summary'],queryFn:()=>Promise.reject(Error('offline')),retry:false,staleTime:0}));
 const next=sourceRuntime({storage:h.storage}).load('lib/queryClient.ts'),reload=next.createEfhcQueryClient();next.activateUserDataOwner(reload,A,false);
 assert.equal(reload.getQueryData(['panels',A,'summary']).active_count,3);
 assert.equal(reload.getQueryData(['referrals',A,'stats']).active_referrals,4);
 c.clear();reload.clear();
});
test('USER switch clears former data and settings; late responses and return cannot restore them',()=>{
 const h=sourceRuntime(),q=h.load('lib/queryClient.ts');
 assert.equal(typeof q.activateUserDataOwner,'function');
 const c=q.createEfhcQueryClient();q.activateUserDataOwner(c,A,false);
 c.setQueryData(['panels',A,'summary'],{active_count:3});
 const settings=h.load('lib/settings.ts');settings.saveSettings({...settings.resetSettings(),lang:'ru',color_theme_id:'CT-03'});
 assert.equal(q.activateUserDataOwner(c,B,false),true);
 assert.equal(c.getQueryData(['panels',A,'summary']),undefined);
 assert.equal(settings.loadSettings().lang,'en');assert.equal(settings.loadSettings().color_theme_id,'CT-01');
 c.setQueryData(['panels',A,'summary'],{active_count:999});
 const next=sourceRuntime({storage:h.storage}).load('lib/queryClient.ts'),reload=next.createEfhcQueryClient();next.activateUserDataOwner(reload,B,false);
 assert.equal(reload.getQueryData(['panels',A,'summary']),undefined);
 q.activateUserDataOwner(c,A,false);assert.equal(c.getQueryData(['panels',A,'summary']),undefined);
 c.clear();reload.clear();
});
test('Admin Global ID selection does not reset USER cache or settings',()=>{
 const h=sourceRuntime(),q=h.load('lib/queryClient.ts');assert.equal(typeof q.activateUserDataOwner,'function');
 const c=q.createEfhcQueryClient();q.activateUserDataOwner(c,A,false);
 c.setQueryData(['panels',A,'summary'],{active_count:3});
 const settings=h.load('lib/settings.ts');settings.saveSettings({...settings.resetSettings(),lang:'ru'});
 assert.equal(q.activateUserDataOwner(c,B,true),false);
 assert.equal(c.getQueryData(['panels',A,'summary']).active_count,3);assert.equal(settings.loadSettings().lang,'ru');c.clear();
});
test('credentials and Admin permissions never enter the persisted USER read model',()=>{
 const h=sourceRuntime(),q=h.load('lib/queryClient.ts'),c=q.createEfhcQueryClient();q.activateUserDataOwner(c,A,false);
 c.setQueryData(['auth','session'],{token:'DO_NOT_PERSIST',roles:['superadmin']});
 c.setQueryData(['panels',A,'summary'],{active_count:2});
 assert.ok(![...h.storage.values()].join('').includes('DO_NOT_PERSIST'));c.clear();
});
test('unavailable storage cannot prevent the zero model or default settings',async()=>{
 const h=sourceRuntime();h.window.localStorage.getItem=()=>{throw Error('blocked');};h.window.localStorage.setItem=()=>{throw Error('blocked');};
 const q=h.load('lib/queryClient.ts'),c=q.createEfhcQueryClient();q.activateUserDataOwner(c,A,false);
 assert.equal(h.load('lib/browserFallback.ts').emptyOwnerSnapshot(A).profile.main_balance,'0.00000000');
 assert.equal((await h.load('lib/settings.ts').loadSettingsAsync()).lang,'en');c.clear();
});
test('offline backend mutations reject without pausing for automatic replay',{timeout:2000},async()=>{
 const q=sourceRuntime().load('lib/queryClient.ts'),c=q.createEfhcQueryClient();
 onlineManager.setOnline(false);
 try{const mutation=c.getMutationCache().build(c,{mutationFn:async()=>{throw Error('offline');}});await assert.rejects(mutation.execute(),/offline/);assert.equal(mutation.state.isPaused,false);}
 finally{onlineManager.setOnline(true);c.clear();}
});
test('all Admin GET views retain their confirmed session-scoped data on transient failure, never on permission denial',async t=>{
 const h=sourceRuntime(),service=h.load('services/adminLinked.service.ts');
 h.window.dispatchEvent=()=>true;
 const auth=h.load('lib/auth-session.ts'),view=h.load('lib/adminViewState.ts');
 auth.storeAuthSession({access_token:'A'.repeat(64),token_type:'Bearer',expires_at:new Date(Date.now()+60_000).toISOString()});
 t.after(()=>auth.clearAuthSession());
 assert.equal(view.rememberAdminView(A,view.captureAdminSession()),true);
 assert.equal(typeof service.readAdminDisplay,'function','shared Admin read model is required');
 const read=service.readAdminDisplay;
 assert.equal((await read(A,'/admin/reports/overview',async()=>({amount:'12.00000000'}))).amount,'12.00000000');
 assert.equal((await read(A,'/admin/reports/overview',async()=>{throw Object.assign(Error('offline'),{status:503});})).amount,'12.00000000');
 await assert.rejects(read(B,'/admin/reports/overview',async()=>{throw Error('offline');}),/offline/);
 await assert.rejects(read(A,'/admin/reports/overview',async()=>{throw Object.assign(Error('denied'),{status:403});}),/denied/);
});
test('display Global ID and cached data are independent of transport credentials; changing USER owner replaces them',()=>{
 const h=sourceRuntime(),display=h.load('lib/displayOwner.ts'),auth=h.load('lib/auth-session.ts'),q=h.load('lib/queryClient.ts');
 assert.equal(typeof display.resolvedDisplayOwner,'function');
 const credential=token=>({access_token:token.repeat(40),token_type:'Bearer',expires_at:'2099-01-01T00:00:00Z'});
 auth.storeAuthSession(credential('A'));
 const c=q.createEfhcQueryClient();q.activateUserDataOwner(c,A,false);
 display.recordResolvedDisplayOwner(A);assert.equal(display.resolvedDisplayOwner(),A);
 auth.storeAuthSession(credential('B'));assert.equal(display.resolvedDisplayOwner(),A);
 auth.clearAuthSession();assert.equal(display.resolvedDisplayOwner(),A);
 c.setQueryData(['panels',A,'summary'],{active_count:3});display.beginDisplayOwnerResolution(true);
 assert.equal(display.resolvedDisplayOwner(),null);assert.equal(c.getQueryData(['panels',A,'summary']).active_count,3);
 display.recordResolvedDisplayOwner(A);assert.equal(display.resolvedDisplayOwner(),A);
 display.recordResolvedDisplayOwner(B);q.activateUserDataOwner(c,B,false);assert.equal(display.resolvedDisplayOwner(),B);
 assert.ok(![...h.storage.values()].join('').includes('A'.repeat(40)));c.clear();
});
test('two windows retain separate active owners, caches and settings over switches',t=>{
 const disk=new Map(),one=sourceRuntime({storage:disk}),two=sourceRuntime({storage:disk});
 const q1=one.load('lib/queryClient.ts'),q2=two.load('lib/queryClient.ts'),c1=q1.createEfhcQueryClient(),c2=q2.createEfhcQueryClient();
 t.after(()=>{c1.clear();c2.clear();});
 q1.activateUserDataOwner(c1,A,false);c1.setQueryData(['panels',A,'summary'],{active_count:3});
 const s1=one.load('lib/settings.ts');s1.saveSettings({...s1.resetSettings(),lang:'ru',color_theme_id:'CT-03'});
 q2.activateUserDataOwner(c2,B,false);c2.setQueryData(['panels',B,'summary'],{active_count:5});
 const s2=two.load('lib/settings.ts');s2.saveSettings({...s2.resetSettings(),lang:'en'});
 assert.equal(s1.loadSettings().lang,'ru');assert.equal(s1.loadSettings().color_theme_id,'CT-03');
 assert.equal(one.load('lib/userDataCache.ts').currentUserDataOwner(),A);
 q1.activateUserDataOwner(c1,'0000000003',false);
 assert.equal(two.load('lib/userDataCache.ts').currentUserDataOwner(),B);assert.equal(c2.getQueryData(['panels',B,'summary']).active_count,5);
 assert.equal(s2.loadSettings().lang,'en');c1.clear();c2.clear();
});
test('local activity preserves the snapshot without refetching; a new page entry refreshes stale data only',async()=>{
 const h=sourceRuntime(),q=h.load('lib/queryClient.ts'),c=q.createEfhcQueryClient(),events=new EventTarget();
 const activity=h.load('lib/frontendActivity.ts');assert.equal(typeof activity.startActivitySync,'function');
 let calls=0;const key=['activity-data'];
 const observer=new QueryObserver(c,{queryKey:key,queryFn:async()=>++calls,retry:false});
 const off=observer.subscribe(()=>{});
 let stop=()=>{};
 try{
  await new Promise(r=>setTimeout(r,10));const before=calls;
  assert.equal(before,1);
  c.setQueryData(key,before,{updatedAt:Date.now()-301_000});
  let localSignals=0;
  events.addEventListener('efhc:local-activity',()=>localSignals++);
  stop=activity.startActivitySync(events);
  for(const type of ['online','pointerdown','keydown','scroll','focus','visibilitychange'])events.dispatchEvent(new Event(type));
  await new Promise(r=>setTimeout(r,10));
  assert.ok(localSignals>0,'local session/UI activity remains available');
  assert.equal(calls,before,'activity must not cause a network read');
  await q.refreshStalePageQueries(c);assert.equal(calls,before+1);
  await q.refreshStalePageQueries(c);assert.equal(calls,before+1,'fresh data is reused');
 }finally{stop();off();c.clear();}
});
test('cached Admin view permits reads and an unsent command only after live same-session recovery',async t=>{
 const h=sourceRuntime(),view=h.load('lib/adminViewState.ts'),auth=h.load('lib/auth-session.ts');
 h.window.dispatchEvent=()=>true;
 auth.storeAuthSession({access_token:'A'.repeat(64),token_type:'Bearer',expires_at:new Date(Date.now()+60_000).toISOString()});
 t.after(()=>auth.clearAuthSession());
 assert.equal(view.rememberAdminView(A,view.captureAdminSession()),true);
 assert.equal(view.markAdminUnavailable(A),true);
 assert.equal(view.cachedAdminView(A),'readonly');
 let requests=0;
 assert.equal(await view.allowAdminCommand('/admin/bank/mint','POST',async()=>{requests++;return {global_id:A,role:'admin'};}),true);
 assert.equal(requests,1);assert.equal(view.cachedAdminView(A),'allowed');
 assert.equal(await view.allowAdminCommand('/admin/bank/mint','POST',async()=>{throw Error('must not refresh a confirmed view');}),true);
 view.markAdminUnavailable(A);
 assert.equal(await view.allowAdminCommand('/admin/bank/mint','POST',async()=>{throw Object.assign(Error('denied'),{status:403});}),false);
 assert.equal(view.cachedAdminView(A),null);assert.equal(view.cachedAdminView(B),null);
});
test('drafts survive reload as text only and reset for a new USER without clearing another window',()=>{
 const disk=new Map(),one=sourceRuntime({storage:disk}),two=sourceRuntime({storage:disk});
 const d1=one.load('lib/ownerDrafts.ts'),d2=two.load('lib/ownerDrafts.ts');
 d1.writeOwnerDraft(A,'exchange.amount','12.345');d2.writeOwnerDraft(B,'exchange.amount','77');
 assert.equal(sourceRuntime({storage:disk,session:one.session}).load('lib/ownerDrafts.ts').readOwnerDraft(A,'exchange.amount'),'12.345');
 d1.resetWindowDrafts(B);assert.equal(d1.readOwnerDraft(B,'exchange.amount'),null);
 assert.equal(d2.readOwnerDraft(B,'exchange.amount'),'77');
 assert.equal(d1.readOwnerDraft(null,'exchange.amount'),null);
});

test('a fresh browser tab restores device-only view choices but never unlocks a previous owner',()=>{
 const disk=new Map(),first=sourceRuntime({storage:disk}),q=first.load('lib/queryClient.ts'),c=q.createEfhcQueryClient();
 q.activateUserDataOwner(c,A,false);
 c.setQueryData(['panels',A,'summary'],{active_count:9});
 const settings=first.load('lib/settings.ts');
 settings.saveSettings({...settings.resetSettings(),lang:'ru',color_theme_id:'CT-03',music_enabled:true});
 const device=disk.get('EFHC_DEVICE_VIEW_PREFERENCES');
 assert.ok(device?.includes('CT-03'));
 assert.ok(!device.includes(A) && !device.includes('access_token') && !device.includes('balance'));
 const second=sourceRuntime({storage:disk,session:new Map()});
 const preferences=second.load('lib/settings.ts').loadSettings();
 assert.equal(preferences.lang,'ru');assert.equal(preferences.color_theme_id,'CT-03');
 assert.equal(preferences.music_enabled,true);
 assert.equal(second.load('lib/displayOwner.ts').resolvedDisplayOwner(),null);
 const reload=second.load('lib/queryClient.ts'),client=reload.createEfhcQueryClient();
 assert.equal(client.getQueryData(['panels',A,'summary']),undefined);
 reload.activateUserDataOwner(client,A,false);
 assert.equal(client.getQueryData(['panels',A,'summary']).active_count,9);
 client.clear();c.clear();
});
test('new tab never adopts a previous owner avatar through unscoped legacy preferences',()=>{
 const disk=new Map(),first=sourceRuntime({storage:disk});
 const settings=first.load('lib/settings.ts');
 const legacy={...settings.resetSettings(),lang:'ru',color_theme_id:'CT-05',
   avatar_source:'social',avatar_social_provider:'telegram',
   avatar_social_url:'https://example.org/person.jpg',
   avatar_custom_images:[],
   avatar_url:null};
 const settingsKey=readFileSync(new URL('../../../frontend/src/lib/settings.ts',import.meta.url),'utf8')
   .match(/\bconst KEY\s*=\s*["']([^"']+)["']/)?.[1];
 assert.ok(settingsKey,'settings storage key must come from production module');
 disk.set(settingsKey,JSON.stringify(legacy));
 const second=sourceRuntime({storage:disk,session:new Map()});
 const recovered=second.load('lib/settings.ts').loadSettings();
 assert.equal(recovered.lang,'ru');
 assert.equal(recovered.color_theme_id,'CT-05');
 assert.equal(recovered.avatar_source,'telegram');
 assert.equal(recovered.avatar_url,null);
 assert.equal(recovered.avatar_social_url,null);
 assert.equal(recovered.avatar_custom_images.length,0);
});
test('verified same-owner marker with empty tab entries recovers durable display data',()=>{
 const disk=new Map(),first=sourceRuntime({storage:disk}),q=first.load('lib/queryClient.ts'),c=q.createEfhcQueryClient();
 q.activateUserDataOwner(c,A,false);
 c.setQueryData(['panels',A,'summary'],{active_count:4});
 c.clear();
 const session=new Map([[storedUserKey,JSON.stringify({owner:A,entries:[]})]]);
 const second=sourceRuntime({storage:disk,session}),reload=second.load('lib/queryClient.ts'),client=reload.createEfhcQueryClient();
 reload.activateUserDataOwner(client,A,false);
 assert.equal(client.getQueryData(['panels',A,'summary']).active_count,4);
 client.clear();
});
test('explicit sign-out forgets personal snapshots but preserves generic appearance',()=>{
 const disk=new Map(),h=sourceRuntime({storage:disk}),q=h.load('lib/queryClient.ts'),c=q.createEfhcQueryClient();
 q.activateUserDataOwner(c,A,false);
 c.setQueryData(['panels',A,'summary'],{active_count:2});
 const settings=h.load('lib/settings.ts');
 settings.saveSettings({...settings.resetSettings(),lang:'ru',color_theme_id:'CT-03'});
 assert.ok(disk.has(storedUserKey+':'+A));
 q.forgetSignedOutUser(c);
 assert.equal(c.getQueryData(['panels',A,'summary']),undefined);
 assert.ok(!disk.has(storedUserKey+':'+A));
 assert.equal(h.load('lib/userDataCache.ts').currentUserDataOwner(),null);
 assert.equal(sourceRuntime({storage:disk,session:new Map()}).load('lib/settings.ts').loadSettings().color_theme_id,'CT-03');
 c.clear();
});
test('embedded locale dictionaries allow immediate shell while network locale refresh is pending',()=>{
 const app=readFileSync(new URL('../../../frontend/src/pages/_app.tsx',import.meta.url),'utf8');
 assert.match(app,/setUiDictLoaded\] = useState\(true\)/);
 assert.match(app,/setRuDictLoaded\] = useState\(true\)/);
 assert.match(app,/setDescDictLoaded\] = useState\(true\)/);
 assert.doesNotMatch(app,/setUiDictLoaded\(false\)|setRuDictLoaded\(false\)|setDescDictLoaded\(false\)/);
 assert.match(app,/setUiDict\(fallback\)/);
});

test('HTTP 403 is not misreported as an expired session in USER screens',()=>{
 class ApiError extends Error { constructor(status){super('permission denied');this.status=status;} }
 const h=sourceRuntime({overrides:{'./api':{ApiError}}});
 const {mapErrorToUi,publicApiErrorMessage}=h.load('lib/publicError.ts');
 const error=new ApiError(403);
 const mapped=mapErrorToUi(error);
 assert.equal(mapped.kind,'permission');
 assert.equal(publicApiErrorMessage(error,key=>key),'Для этой учётной записи действие недоступно.');
});

test('Admin distinguishes permission denial from an expired session without exposing API details',()=>{
 class ApiError extends Error { constructor(status){super('internal detail');this.status=status;} }
 const h=sourceRuntime({overrides:{'./api':{ApiError}}});
 const {adminUiError,adminSafeLoadError}=h.load('lib/adminError.ts');
 assert.equal(adminUiError(new ApiError(401)).i18nKey,'common.session_expired');
 assert.equal(adminUiError(new ApiError(403)).i18nKey,'common.action_not_available_now');
 assert.equal(adminSafeLoadError(new ApiError(403),key=>key),'Для этой учётной записи действие недоступно.');
 assert.equal(adminUiError(new ApiError(500)).i18nKey,'admin.errors.action_failed');
});

test('same Telegram principal restores its last confirmed display after closing the Mini App',()=>{
 const disk=new Map(), first=sourceRuntime({storage:disk});
 const launch=(runtime,id,signed=true)=>{
  const initData=signed?new URLSearchParams({hash:'a'.repeat(64),user:JSON.stringify({id})}).toString():'';
  runtime.window.Telegram={WebApp:{initData,initDataUnsafe:{user:{id}}}};
  return runtime.load('lib/displayOwner.ts');
 };
 const display=launch(first,111);
 display.recordResolvedDisplayOwner(A,'telegram');
 const q1=first.load('lib/queryClient.ts'), client1=q1.createEfhcQueryClient();
 q1.activateUserDataOwner(client1,A,false);
 client1.setQueryData(['panels',A,'summary'],{active_count:9});
 const snap=first.load('lib/browserFallback.ts').emptyOwnerSnapshot(A);
 snap.profile.total_generated_kwh="6.00000000";
 snap.profile.available_kwh="12.00000000";
 snap.panels.active_count=9;
 snap.meta.server_now_iso=new Date().toISOString();
 snap.meta.gen_per_sec_effective="0.00006228";
 client1.setQueryData(['syncSnapshot',A],snap);
 const reopened=sourceRuntime({storage:disk,session:new Map()});
 const restored=launch(reopened,111);
 assert.equal(restored.resolvedDisplayOwner(),A,'cold Telegram launch with previously confirmed association');
 restored.beginDisplayOwnerResolution();
 assert.equal(restored.resolvedDisplayOwner(),A,'re-login does not blank the same display');
 const q2=reopened.load('lib/queryClient.ts'),client2=q2.createEfhcQueryClient();
 q2.activateUserDataOwner(client2,restored.resolvedDisplayOwner(),false);
 assert.equal(client2.getQueryData(['panels',A,'summary']).active_count,9);
 assert.equal(client2.getQueryData(['syncSnapshot',A]).profile.total_generated_kwh,"6.00000000");
 assert.equal(client2.getQueryData(['syncSnapshot',A]).meta.gen_per_sec_effective,"0.00006228");
 assert.equal(reopened.load('lib/auth-session.ts').readAuthSession(),null,'display is not authentication');
 assert.equal(launch(sourceRuntime({storage:disk}),222).resolvedDisplayOwner(),null);
 assert.equal(launch(sourceRuntime({storage:disk}),111,false).resolvedDisplayOwner(),null);
 assert.equal(sourceRuntime({storage:disk}).load('lib/displayOwner.ts').resolvedDisplayOwner(),null);
 restored.beginDisplayOwnerResolution(true);
 assert.equal(restored.resolvedDisplayOwner(),null,'explicit transition hides the old identity');
 restored.recordResolvedDisplayOwner(B,'telegram');
 assert.equal(launch(sourceRuntime({storage:disk}),111).resolvedDisplayOwner(),B);
 restored.forgetResolvedDisplayOwner();
 assert.equal(launch(sourceRuntime({storage:disk}),111).resolvedDisplayOwner(),null);
 client1.clear();client2.clear();
});

test('Telegram native storage preserves the same confirmed display when all WebView storage disappears',async()=>{
 const A='0000000042',B='0000000043',disk=new Map();
 const confirmed=(runtime,id)=>{
  runtime.window.location={origin:"https://fixture.test"};
  runtime.window.Telegram={WebApp:{
   initData:new URLSearchParams({hash:'a'.repeat(64),user:JSON.stringify({id})}).toString(),
   initDataUnsafe:{user:{id}},isVersionAtLeast:()=>true,
   DeviceStorage:{
    setItem:(key,value,callback)=>{disk.set(key,value);callback(null,true);},
    getItem:(key,callback)=>callback(null,disk.get(key)??null),
    removeItem:(key,callback)=>{disk.delete(key);callback(null,true);},
   },
  }};
  return {
   display:runtime.load('lib/displayOwner.ts'),
   cache:runtime.load('lib/userDataCache.ts'),
   q:runtime.load('lib/queryClient.ts'),
  };
 };
 const first=sourceRuntime({storage:new Map(),session:new Map()}), f=confirmed(first,111);
 const client=f.q.createEfhcQueryClient();
 f.q.activateUserDataOwner(client,A,false);
 f.display.recordResolvedDisplayOwner(A,'telegram');
 const snap=first.load('lib/browserFallback.ts').emptyOwnerSnapshot(A);
 snap.profile.total_generated_kwh="6.00000000";
 snap.profile.available_kwh="12.00000000";
 snap.panels.active_count=9;
 snap.meta.server_now_iso=new Date().toISOString();
 snap.meta.gen_per_sec_effective="0.00006228";
 client.setQueryData(['syncSnapshot',A],snap);
 client.setQueryData(['panels',A,'summary'],{active_count:9});
 const saved=[...disk.values()].join('');
 assert.ok(saved.includes("6.00000000")&&saved.includes("0.00006228"));
 assert.ok(!saved.includes("access_token")&&!saved.includes("roles"));
 // This is a new WebView with no prior localStorage or sessionStorage.
 const second=sourceRuntime({storage:new Map(),session:new Map()}), s=confirmed(second,111);
 const next=s.q.createEfhcQueryClient();
 await s.cache.restoreTelegramDeviceCache(next);
 assert.equal(s.display.resolvedDisplayOwner(),A);
 assert.equal(next.getQueryData(['syncSnapshot',A]).profile.total_generated_kwh,"6.00000000");
 assert.equal(next.getQueryData(['panels',A,'summary']).active_count,9);
 assert.equal(second.load('lib/auth-session.ts').readAuthSession(),null);
 // Deliberately return A's native envelope to a different SDK principal.
 const foreign=sourceRuntime({storage:new Map(),session:new Map()}), x=confirmed(foreign,222);
 const rejected=x.q.createEfhcQueryClient();
 await x.cache.restoreTelegramDeviceCache(rejected);
 assert.equal(x.display.resolvedDisplayOwner(),null);
 assert.equal(rejected.getQueryData(['syncSnapshot',A]),undefined);
 s.display.forgetResolvedDisplayOwner();
 assert.equal(disk.size,0);
 client.clear();next.clear();rejected.clear();
});
