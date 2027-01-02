import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {createRequire} from "node:module";
import {sourceRuntime} from "../helpers/source-runtime.mjs";
const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json", import.meta.url));
const {QueryObserver,QueryClient} = require("@tanstack/react-query");
const owner = "0000000088";
const nextTick = () => new Promise(resolve => setImmediate(resolve));

test("ordinary reads share 60/300-second freshness without background polling", async () => {
  const h = sourceRuntime();
  const {createEfhcQueryClient, pageReadFreshnessMs, refreshStalePageQueries} = h.load("lib/queryClient.ts");
  const client = createEfhcQueryClient();
  const opt = client.getDefaultOptions().queries;
  assert.equal(opt.refetchOnWindowFocus,false);
  assert.equal(opt.refetchOnReconnect,false);
  assert.equal(opt.refetchInterval,false);
  assert.equal(opt.retry,0);
  assert.equal(pageReadFreshnessMs(["accountBalance",owner],"/wallet"),60_000);
  assert.equal(pageReadFreshnessMs(["accountBalance",owner],"/"),900_000);
  assert.equal(pageReadFreshnessMs(["panels",owner],"/panels"),900_000);
  assert.equal(pageReadFreshnessMs(["panels",owner],"/panels/portfolio"),900_000);
  assert.equal(pageReadFreshnessMs(["accountBalance",owner],"/admin/users"),0);
  h.window.location = {pathname:"/wallet"};
  assert.equal(pageReadFreshnessMs(["accountBalance",owner]),60_000);
  assert.equal(pageReadFreshnessMs(["referrals",owner,"stats"]),300_000);
  assert.equal(pageReadFreshnessMs(["public-static","faq","ru"]),Infinity);
  const counts = [0,0];
  const keys = [["accountBalance",owner],["referrals",owner,"stats"]];
  const observers = keys.map((queryKey,i) => {
    client.setQueryData(queryKey,{initial:true});
    return new QueryObserver(client,{queryKey,queryFn:async()=>{counts[i]++; return {count:counts[i]};}});
  });
  const stop = observers.map(o=>o.subscribe(()=>{}));
  try {
    await nextTick();
    await refreshStalePageQueries(client);
    assert.deepEqual(counts,[0,0]);
    for (const key of keys) client.setQueryData(key,{old:true},{updatedAt:Date.now()-61_000});
    await Promise.all([refreshStalePageQueries(client),refreshStalePageQueries(client)]);
    assert.deepEqual(counts,[1,0]);
    await refreshStalePageQueries(client);
    assert.deepEqual(counts,[1,0]);
    client.setQueryData(keys[1],{old:true},{updatedAt:Date.now()-301_000});
    await refreshStalePageQueries(client);
    assert.deepEqual(counts,[1,1]);
    await client.invalidateQueries({queryKey:keys[0]});
    assert.deepEqual(counts,[2,1],"confirmed change must still invalidate immediately");
  } finally {stop.forEach(fn=>fn());client.clear();}
});

test("local input cannot trigger an ordinary network read", async () => {
  const h = sourceRuntime();
  const {startActivitySync} = h.load("lib/frontendActivity.ts");
  const {createEfhcQueryClient,refreshStalePageQueries} = h.load("lib/queryClient.ts");
  const client = createEfhcQueryClient(), key=["accountBalance",owner];
  let calls=0;
  client.setQueryData(key,{initial:true});
  const observer=new QueryObserver(client,{queryKey:key,queryFn:async()=>{calls++;return {calls};}});
  const unsubscribe=observer.subscribe(()=>{});
  const events=new EventTarget();
  const stop=startActivitySync(events);
  try {
    client.setQueryData(key,{old:true},{updatedAt:Date.now()-61_000});
    for(const event of ["pointerdown","pointermove","touchstart","scroll","keydown","focus","visibilitychange","online"]) {
      for(let i=0;i<20;i++)events.dispatchEvent(new Event(event));
    }
    await nextTick();
    assert.equal(calls,0);
    await refreshStalePageQueries(client,"/wallet");
    assert.equal(calls,1);
  } finally {stop();unsubscribe();client.clear();}
});

test("failed ordinary reads respect the retry interval on later entry", () => {
  const {isPageReadDue}=sourceRuntime().load("lib/queryClient.ts");
  const now=1_000_000;
  const state={dataUpdatedAt:0,errorUpdatedAt:now-5_000,isInvalidated:false,fetchStatus:"idle"};
  assert.equal(isPageReadDue({queryKey:["accountBalance",owner],state},now),false);
  assert.equal(isPageReadDue({queryKey:["accountBalance",owner],state:{...state,errorUpdatedAt:now-60_000}},now,"/wallet"),true);
  assert.equal(isPageReadDue({queryKey:["accountBalance",owner],state:{...state,fetchStatus:"fetching"}},now),false);
});


test("ordinary USER hooks inherit the shared freshness policy and keep settlement separate", () => {
  const {pageReadFreshnessMs}=sourceRuntime().load("lib/queryClient.ts");
  for (const key of [
    ["referrals",owner,"list","active"],["tasksCatalog"],["tasksMy",owner],["tasksEarnings",owner],
    ["profile",owner,"avatar"],["profile",owner,"avatar-sources"],
    ["profile",owner,"photo-sources"],["profile",owner,"username"],["skins","mine",owner],["skins","catalog"],["skins","switcher",owner],
    ["ranks",owner,"my-plus-top"],["ranks",owner,"top"],["hub","links","public"],["hub","support-links"]
  ]) assert.equal(pageReadFreshnessMs(key),300_000,JSON.stringify(key));
  for (const key of [["browser-shop","catalog"],["browser-shop","bootstrap"],["browser-shop","profile"],["shop-launcher","truth"]]) {
    assert.equal(pageReadFreshnessMs(key),60_000,JSON.stringify(key));
  }
  for (const name of ["useReferrals","useTasks","useProfile","useAvatarPreference","useSkins","useRanks","useHub","useShopLauncher"]) {
    const source=readFileSync(new URL("../../../frontend/src/queries/"+name+".ts",import.meta.url),"utf8");
    assert.doesNotMatch(source,/staleTime:\s*(?:5|10|30|60)_000/);
  }
  const shop=readFileSync(new URL("../../../frontend/src/queries/useBrowserShop.ts",import.meta.url),"utf8");
  assert.doesNotMatch(shop.slice(shop.indexOf("export function useBrowserShopBootstrap"),shop.indexOf("export function useBrowserShopIntentStatus")),/staleTime:/);
  const settlement=shop.slice(shop.indexOf("export function useBrowserShopIntentStatus"),shop.indexOf("export function useBrowserShopCreateIntent"));
  assert.match(settlement,/refetchIntervalInBackground: true/);
  assert.match(settlement,/TERMINAL\.has\(raw\) \? false : 5_000/);
});

test("Shop display is bound to its verified handoff independently of native guest identity while intent checks stay live", () => {
  let revision=1, id=owner;
  const runtime=sourceRuntime({overrides:{
    "@tanstack/react-query": {useQuery: options => options},
    "../auth/AuthSessionProvider": {useAuthOwnerGlobalId: () => id},
    "../lib/auth-session": {getAuthSessionRevision: () => revision},
    "../services/browserShop.service": {},
    "../services/shopLauncher.service": {},
    "../lib/portal/shopLauncher": {},
  }});
  const shop=runtime.load("queries/useBrowserShop.ts");
  const launcher=runtime.load("queries/useShopLauncher.ts");
  for (const read of [shop.useBrowserShopBootstrap, shop.useBrowserShopProfile]) {
    const initial=read("a");
    assert.equal(initial.staleTime,undefined);
    assert.equal(read("").enabled,false);
    assert.notDeepEqual(read("b").queryKey,initial.queryKey);
    id="1234567890";
    assert.deepEqual(read("a").queryKey,initial.queryKey);
    id=owner;
    revision++;
    assert.deepEqual(read("a").queryKey,initial.queryKey);
  }
  const truth=launcher.useShopLauncherTruth();
  revision++;
  assert.notDeepEqual(launcher.useShopLauncherTruth().queryKey,truth.queryKey);
  const intent=shop.useBrowserShopIntentStatus("a","1");
  assert.equal(intent.staleTime,0);
  for (const event of ["refetchOnMount","refetchOnWindowFocus","refetchOnReconnect"]) assert.equal(intent[event],"always");
  assert.equal(intent.refetchInterval({state:{data:{status:"PENDING"}}}),5000);
  assert.equal(intent.refetchInterval({state:{data:{status:"CONFIRMED"}}}),false);
});

test("avatar source list is requested only by the editor or an active provider selection", () => {
  const realAvatarPreference = sourceRuntime().load("lib/avatarPreference.ts");
  for (const [selection,editor,globalId,expected] of [
    ["system",false,owner,false],["icon",false,owner,false],["url",false,owner,false],
    ["provider",false,owner,true],["system",true,owner,true],["system",true,null,false]
  ]) {
    let enabled;
    const h=sourceRuntime({overrides:{
      "react":{useRef:value=>({current:value})},
      "@tanstack/react-query":{
        useQuery:options=>{
          if(options.queryKey[2]==="avatar-sources") {enabled=options.enabled;return {};}
          return {data:{preference:{selection:{kind:selection}}}};
        },
        useQueryClient:()=>({}),useMutation:()=>({})
      },
      "../auth/AuthSessionProvider":{useAuthOwnerGlobalId:()=>globalId},
      "../lib/api":{apiRequest:()=>{throw Error("unexpected request");}},
      "../lib/avatarPreference":{...realAvatarPreference, ICON_FALLBACK:{kind:"icon"},resolveAvatar:()=>({kind:"icon"})}
    }});
    h.load("queries/useAvatarPreference.ts").useAvatarPreference(editor);
    const actual=typeof enabled==="function" ? enabled({state:{status:"pending"}}) : enabled;
    assert.equal(actual,expected,selection+":"+editor+":"+globalId);
  }
});


test("FAQ persisted data follows its asset revision without evicting unrelated catalogues", () => {
  const persistence=readFileSync(new URL("../../../frontend/src/lib/publicCatalogPersistence.ts",import.meta.url),"utf8");
  const key = /const STORAGE_KEY = "([^"]+)"/.exec(persistence)?.[1];
  assert.ok(key, "Reuse the existing public catalogue storage identity");
  const manifest=JSON.parse(readFileSync(new URL("../../../frontend/release-assets-manifest.json",import.meta.url),"utf8"));
  const current=manifest.files["public/faq/ru.json"];
  const timestamp=Date.now()-600_000;
  const storage=new Map([[key,JSON.stringify([
    {key:["public-static","faq","ru"],data:{title:"matching"},updatedAt:timestamp,assetRevision:current},
    {key:["public-static","faq","en"],data:{title:"old release"},updatedAt:timestamp,assetRevision:"old"},
    {key:["public-static","faq","uk"],data:{title:"unversioned"},updatedAt:timestamp},
    {key:["tasksCatalog"],data:{items:[]},updatedAt:timestamp}
  ])]]);
  const h=sourceRuntime({storage});
  const client=h.load("lib/queryClient.ts").createEfhcQueryClient();
  const catalog=h.load("lib/publicCatalogPersistence.ts");
  catalog.hydratePublicCatalogQueries(client);
  assert.equal(client.getQueryData(["public-static","faq","ru"]).title,"matching");
  assert.equal(client.getQueryData(["public-static","faq","en"]),undefined);
  assert.equal(client.getQueryData(["public-static","faq","uk"]),undefined);
  assert.ok(client.getQueryData(["tasksCatalog"]));
  client.clear();
});


test("current FAQ snapshot is restored before the first observer request", async () => {
  const read = (p) => readFileSync(new URL("../../../frontend/"+p,import.meta.url),"utf8");
  assert.match(read("src/pages/_app.tsx"), /useBeforePaintEffect\(\(\) => restorePublicCatalogAfterMount\(queryClient\), \[queryClient\]\)/);
  const key=/const STORAGE_KEY = "([^"]+)"/.exec(read("src/lib/publicCatalogPersistence.ts"))?.[1];
  assert.ok(key);
  const revision=JSON.parse(read("release-assets-manifest.json")).files["public/faq/ru.json"];
  for (const [storedRevision,expected] of [[revision,0],["old",1]]) {
    const queryKey=["public-static","faq","ru"];
    const h=sourceRuntime({storage:new Map([[key,JSON.stringify([{key:queryKey,data:{title:"cached"},updatedAt:Date.now()-600_000,assetRevision:storedRevision}])]])});
    const {createEfhcQueryClient,restorePublicCatalogAfterMount}=h.load("lib/queryClient.ts");
    const client=createEfhcQueryClient();
    const stopPersistence=restorePublicCatalogAfterMount(client);
    let requests=0;
    const observer=new QueryObserver(client,{queryKey,queryFn:async()=>{requests++;return {title:"loaded"};}});
    const stopObserver=observer.subscribe(()=>{});
    try {
      await nextTick();
      assert.equal(requests,expected);
    } finally {stopObserver();stopPersistence();client.clear();}
  }
});

test("username reads use profile freshness, not an unconditional stale override", () => {
  const source=readFileSync(new URL("../../../frontend/src/components/profile/ProfileUsernameEditor.tsx",import.meta.url),"utf8");
  assert.doesNotMatch(source,/staleTime:/);
  const {pageReadFreshnessMs}=sourceRuntime().load("lib/queryClient.ts");
  assert.equal(pageReadFreshnessMs(["profile",owner,"username"]),300_000);
  assert.match(source,/result.global_id !== owner/);
  assert.match(source,/beforeSend: stillCurrent/);
});

test("existing owner settings never cause a discarded cloud read on a new window", async () => {
  const storage=new Map();let reads=0;
  const runtime = id=>sourceRuntime({storage,session:new Map(),overrides:{
    "./userDataCache":{currentUserDataOwner:()=>id},
    "./telegram":{telegramCloudStorageGet:async()=>{reads++;return null;},telegramCloudStorageSet:async()=>true}
  }}).load("lib/settings.ts");
  const first=runtime(owner);
  first.saveSettings({...first.resetSettings(),lang:"ru",color_theme_id:"CT-03"});
  const second=runtime(owner);
  const local=await second.loadSettingsAsync();
  assert.equal(local.lang,"ru");
  assert.equal(local.color_theme_id,"CT-03");
  assert.equal(reads,0);
  const other=runtime("0000000089");
  await other.loadSettingsAsync();
  assert.equal(reads,1,"a new owner still receives their own cloud recovery");
});


test("settings hydration saves locally without echoing restored values to cloud", async () => {
  const app=readFileSync(new URL("../../../frontend/src/pages/_app.tsx",import.meta.url),"utf8");
  assert.match(app,/const restoreLocal = \(\) => \{\s*const next = loadSettings\(\);\s*initialLocalSettingsRef.current = next;\s*setSettings\(next\);/);
  assert.match(app,/const ready = restoreLocal;/);
  const restore=app.slice(app.indexOf("void loadSettingsAsync()"),app.indexOf("// Apply theme immediately"));
  assert.match(restore,/initialLocalSettingsRef.current = next;\s*saveSettings\(next\);\s*setSettings\(next\);/);
  assert.doesNotMatch(restore,/saveSettingsAsync/);
  assert.match(app,/if \(settings !== initialLocalSettingsRef.current\) void saveSettingsAsync\(settings\)/);
  let reads=0,writes=0;
  const h=sourceRuntime({overrides:{
    "./userDataCache":{currentUserDataOwner:()=>owner},
    "./telegram":{
      telegramCloudStorageGet:async()=>{reads++;return JSON.stringify({interface_settings_version:4,lang:"ru",color_theme_id:"CT-03"});},
      telegramCloudStorageSet:async()=>{writes++;return true;}
    }
  }});
  const s=h.load("lib/settings.ts");
  const restored=await s.loadSettingsAsync();
  s.saveSettings(restored);
  assert.equal(reads,1);
  assert.equal(writes,0);
  assert.equal(s.loadSettings().color_theme_id,"CT-03");
  await s.saveSettingsAsync({...restored,color_theme_id:"CT-04"});
  assert.equal(writes,1,"a real settings change is still synchronized");
});


test("tasks error recovery retries only failed requested reads", () => {
  const source=readFileSync(new URL("../../../frontend/src/pages/tasks.tsx",import.meta.url),"utf8");
  const body=source.match(/const refresh = \(\): void => \{([\s\S]*?)\n  \};/)?.[1];
  assert.ok(body);
  const retry=new Function("globalId","catalogQuery","myTasksQuery","earningsQuery","hapticSelection","ctx",body);
  for (const [id,errors,fetching,expected] of [
    [owner,[true,false,false],[false,false,false],[1,0,0]],
    [owner,[false,true,true],[false,false,false],[0,1,1]],
    [owner,[true,true,true],[true,false,true],[0,1,0]],
    [null,[true,true,true],[false,false,false],[1,0,0]],
    [owner,[false,false,false],[false,false,false],[0,0,0]]
  ]) {
    const calls=[0,0,0];
    const qs=errors.map((isError,i)=>({isError,isFetching:fetching[i],refetch:()=>{calls[i]++;}}));
    retry(id,...qs,()=>{},{settings:{haptics_enabled:false}});
    assert.deepEqual(calls,expected);
  }
});


test("Admin overview page reads refresh each entry and deduplicate concurrent reads", async()=>{
  const client=new QueryClient({defaultOptions:{queries:{retry:0}}});
  const path="/admin/reports/overview";
  let calls=0,revision=1,epoch=1,view="allowed";
  const sessionView={cachedAdminView:id=>id===owner?view:null,getAdminViewEpoch:()=>epoch};
  const runtime=sourceRuntime({overrides:{
    "react":{useCallback:fn=>fn},
    "@tanstack/react-query":{useQueryClient:()=>client,useMutation:()=>({mutateAsync:async()=>{}})},
    "../auth/AuthSessionProvider":{useAuthSessionController:()=>({context:{global_id:owner}}),useAuthOwnerGlobalId:()=>owner},
    "../lib/adminViewState":sessionView,
    "./adminViewState":sessionView,
    "../lib/auth-session":{getAuthSessionRevision:()=>revision},
    "../lib/queryClient":{FAST_READ_MS:60_000},
    "../lib/api/generated/adminSeams":{ADMIN_REPORTS_OVERVIEW_PATH:path,ADMIN_HUB_LINKS_PATH:"/admin/hub/links",ADMIN_TASKS_PATH:"/admin/tasks/"},
    "../services/adminLinked.service":{
      readAdminDisplay:async(id,p,fetchConfirmed)=>fetchConfirmed(),
      adminLinkedRequest:async()=>({calls:++calls})
    }
  }});
  const {useAdminLinkedTransport,adminLinkedKeys}=runtime.load("queries/useAdminLinkedTransport.ts");
  let request=useAdminLinkedTransport();
  try {
    await Promise.all([request(path,"GET",{},"page"),request(path,"GET",{},"page")]);
    assert.equal(calls,1);
    await request(path,"GET",{},"page");
    assert.equal(calls,2);
    const key=[...adminLinkedKeys.request(path),owner,revision,epoch,"confirmed-display"];
    client.setQueryData(key,{old:true},{updatedAt:Date.now()-61_000});
    await request(path,"GET",{},"page");assert.equal(calls,3);
    await request(path,"GET");assert.equal(calls,4,"explicit fresh read is not delayed");
    await client.invalidateQueries({queryKey:adminLinkedKeys.all});
    await request(path,"GET",{},"page");assert.equal(calls,5);
    await request("/admin/access","GET",{},"page");await request("/admin/access","GET",{},"page");
    assert.equal(calls,7,"security reads never reuse the page snapshot");
    await request(path,"GET",{requestId:"trace"},"page");assert.equal(calls,8);
    view="readonly";await request(path,"GET",{},"page");assert.equal(calls,9);
    view="allowed";revision++;epoch++;request=useAdminLinkedTransport();
    await request(path,"GET",{},"page");assert.equal(calls,10,"new session cannot reuse the previous session snapshot");
  } finally {client.clear();}
});


test("Admin display catalogs refresh on each entry but task pre-command checks remain separate",async()=>{
  const client=new QueryClient({defaultOptions:{queries:{retry:0}}});
  const overview="/admin/reports/overview",hub="/admin/hub/links",tasks="/admin/tasks/";
  let calls=0;
  const sessionView={cachedAdminView:id=>id===owner?"allowed":null,getAdminViewEpoch:()=>1};
  const runtime=sourceRuntime({overrides:{
    "react":{useCallback:fn=>fn},
    "@tanstack/react-query":{useQueryClient:()=>client,useMutation:()=>({mutateAsync:async()=>{}})},
    "../auth/AuthSessionProvider":{useAuthSessionController:()=>({context:{global_id:owner}}),useAuthOwnerGlobalId:()=>owner},
    "../lib/adminViewState":sessionView,"./adminViewState":sessionView,
    "../lib/auth-session":{getAuthSessionRevision:()=>1},
    "../lib/queryClient":{FAST_READ_MS:60_000},
    "../lib/api/generated/adminSeams":{ADMIN_REPORTS_OVERVIEW_PATH:overview,ADMIN_HUB_LINKS_PATH:hub,ADMIN_TASKS_PATH:tasks},
    "../services/adminLinked.service":{readAdminDisplay:async(id,p,fn)=>fn(),adminLinkedRequest:async()=>({calls:++calls})}
  }});
  const request=runtime.load("queries/useAdminLinkedTransport.ts").useAdminLinkedTransport();
  try {
    for(const p of [hub,tasks+"?limit=25",tasks+"?limit=25&cursor=next"]){
      const before=calls;
      await request(p,"GET",{},"page");await request(p,"GET",{},"page");
      assert.equal(calls,before+2);
      await request(p,"GET",{},"display-refresh");
      assert.equal(calls,before+3);
    }
    const p=tasks+"?limit=25",before=calls;
    await request(p,"GET");await request(p,"GET");
    assert.equal(calls,before+2,"pre-command reads must not reuse the page snapshot");
    await client.invalidateQueries({queryKey:["admin-linked"]});
    await request(p,"GET",{},"page");assert.equal(calls,before+3);
    for(const protectedPath of ["/admin/access","/admin/ads/providers","/admin/withdrawals/123/payout-reservation"]){
      const n=calls;await request(protectedPath,"GET",{},"page");await request(protectedPath,"GET",{},"page");assert.equal(calls,n+2);
    }
  }finally{client.clear();}
});

test("Admin bonus analytics requests only the aggregate, without a personal list or export",()=>{
  const source=readFileSync(new URL("../../../frontend/src/pages/admin/bonuses.tsx",import.meta.url),"utf8");
  assert.match(source,/summary_only: "true"/);
  assert.match(source,/useAdminFirstPage<BonusActivity>\(\s*ADMIN_BONUSES_PATH, queryString, true, periodMs/);
  assert.doesNotMatch(source,/useAdminPageGlobalIdSelection|downloadNativeAdminLog|Начисления по Global ID|Операции пользователя|Источник истории|global_id",/);
});

test("Admin first pages share only validated results within the operator, session and filters", async () => {
  const client = new QueryClient({defaultOptions:{queries:{retry:false}}});
  const logs = "/admin/logs/transfers", bonuses = "/admin/bonuses";
  let revision = 1, epoch = 1, view = "allowed", operator = owner;
  let subject = "1234567890", offline = false, checks = 0;
  const paths = [];
  const runtime = sourceRuntime({overrides:{
    "react": {useCallback: fn => fn},
    "@tanstack/react-query": {useQuery: options => options, useQueryClient: () => client},
    "../auth/AuthSessionProvider": {
      useAuthSessionController: () => ({context:{global_id:operator}}),
      useAuthOwnerGlobalId: () => operator,
    },
    "../lib/admin": {fetchAdminAccess: async () => { checks++; return !offline; }},
    "../lib/adminViewState": {
      cachedAdminView: () => view, getAdminViewEpoch: () => epoch,
      revalidateAdminView: async (id, refresh) => {
        assert.equal(id, operator);
        if (await refresh()) view = "allowed";
      },
    },
    "../lib/auth-session": {getAuthSessionRevision: () => revision},
    "../lib/queryClient": {FAST_READ_MS:60_000},
    "../lib/api/generated/adminSeams": {ADMIN_LOGS_TRANSFERS_PATH:logs, ADMIN_BONUSES_PATH:bonuses},
    "../services/adminLinked.service": {
      readAdminDisplay: async (id, path, read, mode) => {
        assert.equal(mode,"live");
        return read();
      },
      adminLinkedRequest: async ({path}) => {
        paths.push(path);
        if (offline) throw Error("offline");
        return {ok:true, summary:{total_count:1}, items:[{global_id:subject}]};
      },
    },
  }});
  const {useAdminFirstPage} = runtime.load("queries/useAdminLinkedTransport.ts");
  const page = (endpoint, source="all", enabled=true, period) =>
    useAdminFirstPage(endpoint, "global_id=1234567890&source="+source, enabled, period);
  try {
    const log = page(logs);
    assert.equal(page(bonuses,"all",false).enabled,false);
    await Promise.all([client.fetchQuery(log),client.fetchQuery(log)]);
    assert.equal(paths.length,1,"simultaneous reads share one request");
    await client.fetchQuery(page(logs));
    assert.equal(paths.length,2,"another entry revalidates");
    const first = client.getQueryState(log.queryKey);
    const previous = Date.now()-60_001;
    client.setQueryData(log.queryKey,first.data,{updatedAt:previous});
    offline=true;
    await assert.rejects(client.fetchQuery(log),/offline/);
    offline=false;
    subject="2345678901";
    await assert.rejects(client.fetchQuery(log),/scope_unproven/);
    await assert.rejects(client.fetchQuery(page(bonuses)),/scope_violation/);
    assert.equal(client.getQueryState(log.queryKey).dataUpdatedAt,previous);
    assert.equal(client.getQueryData(log.queryKey),first.data);
    subject="1234567890";
    view="readonly";
    offline=true;
    const beforeRecovery=paths.length;
    await assert.rejects(log.queryFn(),/CONTEXT_CHANGED/);
    assert.equal(paths.length,beforeRecovery);
    assert.equal(checks,1);
    offline=false;
    await Promise.all([log.queryFn(),page(bonuses).queryFn()]);
    assert.equal(checks,2,"one shared live access check for both retries");
    assert.equal(paths.length,beforeRecovery+2);
    assert.equal(view,"allowed");
    const relative = page(bonuses,"tasks",true,86400000);
    const snapshot = await client.fetchQuery(relative);
    assert.match(snapshot.params,/date_from=/);
    const beforeReentry = paths.length;
    assert.match((await client.fetchQuery(page(bonuses,"tasks",true,86400000))).params,/date_from=/);
    assert.equal(paths.length,beforeReentry+1);
    assert.notDeepEqual(relative.queryKey,page(bonuses,"tasks").queryKey);
    assert.notDeepEqual(relative.queryKey,page(bonuses,"manual",true,86400000).queryKey);
    view=null;
    assert.equal(page(logs).enabled,false);
    assert.equal(client.getQueryData(page(logs).queryKey),undefined);
    view="allowed";
    revision++;
    assert.notDeepEqual(log.queryKey,page(logs).queryKey);
    await assert.rejects(log.queryFn(),/CONTEXT_CHANGED/);
    const next=page(logs);
    epoch++;
    assert.notDeepEqual(next.queryKey,page(logs).queryKey);
    const current=page(logs);
    operator="1234567891";
    assert.notDeepEqual(current.queryKey,page(logs).queryKey);
  } finally { client.clear(); }
});

test("Admin history and analytical reads revalidate per entry without sharing transaction authority",async()=>{
  const client=new QueryClient({defaultOptions:{queries:{retry:0}}});
  let calls=0;
  const sessionView={cachedAdminView:id=>id===owner?"allowed":null,getAdminViewEpoch:()=>1};
  const runtime=sourceRuntime({overrides:{
    "react":{useCallback:fn=>fn},
    "@tanstack/react-query":{useQueryClient:()=>client,useMutation:()=>({mutateAsync:async()=>{}})},
    "../auth/AuthSessionProvider":{useAuthSessionController:()=>({context:{global_id:owner}}),useAuthOwnerGlobalId:()=>owner},
    "../lib/adminViewState":sessionView,"./adminViewState":sessionView,
    "../lib/auth-session":{getAuthSessionRevision:()=>1},
    "../lib/queryClient":{FAST_READ_MS:60_000},
    "../lib/api/generated/adminSeams":{ADMIN_REPORTS_OVERVIEW_PATH:"/admin/reports/overview",ADMIN_HUB_LINKS_PATH:"/admin/hub/links",ADMIN_TASKS_PATH:"/admin/tasks/"},
    "../services/adminLinked.service":{readAdminDisplay:async(id,p,fn)=>fn(),adminLinkedRequest:async()=>({calls:++calls})}
  }});
  const request=runtime.load("queries/useAdminLinkedTransport.ts").useAdminLinkedTransport();
  try{
    const displayPaths=["/admin/users/"+owner+"/history?limit=20","/admin/users/0000000089/history?limit=20","/admin/referrals/summary?global_id="+owner+"&limit=1","/admin/withdrawals?status=PENDING&limit=200","/admin/reports/withdrawals?range_hours=168&bucket=day","/admin/observability/summary",
      "/admin/observability/timeseries?metric=efhc_transfer_count&bucket=hour&range_hours=24",
      "/admin/ads/dashboard?period=7d", "/admin/ads/dashboard?period=24h",
      "/admin/ads/revenue-optimizer?period=30d&min_requests=20",
      "/admin/shop/orders?limit=20", "/admin/shop/orders/status-counters",
      "/admin/efhc-deposits/runtime-summary", "/admin/efhc-deposits/inbox?limit=20",
      "/admin/efhc-deposits/unmatched?limit=20&global_id="+owner];
    for(const p of displayPaths){
      const n=calls;await request(p,"GET",{},"page");await request(p,"GET",{},"page");assert.equal(calls,n+2);
      await request(p,"GET",{},"display-refresh");assert.equal(calls,n+3);
      await request(p,"GET");assert.equal(calls,n+4);
    }
    for(const p of ["/admin/users/"+owner,"/admin/withdrawals/1/outcome-preview?mode=auto","/admin/withdrawals/1/payout-reservation","/api/health/runtime","/admin/referrals/logs?global_id="+owner]){
      const n=calls;await request(p,"GET",{},"page");await request(p,"GET",{},"page");assert.equal(calls,n+2);
    }
  }finally{client.clear();}
});

test("Admin user history fetch is triggered by entry or subject selection, not loading completion",()=>{
  const source=readFileSync(new URL("../../../frontend/src/pages/admin/users.tsx",import.meta.url),"utf8");
  assert.match(source,/void loadHistory\(selected.global_id, null, false, "page"\);\s*\}\s*\}, \[activeTab, selected\?\.global_id, historySelectionRevision\]\);/);
  assert.doesNotMatch(source,/\}, \[[^\]]*historyLoading[^\]]*\]\);/);
  assert.match(source,/if \(generation !== historyRequestGeneration.current\) return;/);
  assert.match(source,/historyFirstResponse.current.raw === raw\) return;/);
  assert.match(source,/onRefresh=\{\(\) => void loadHistory\(selected.global_id\)\}/);
});


test("Admin panels display list refreshes on entry without caching lifecycle reads",async()=>{
  const client=new QueryClient({defaultOptions:{queries:{retry:0}}});
  let calls=0;
  const sessionView={cachedAdminView:id=>id===owner?"allowed":null,getAdminViewEpoch:()=>1};
  const runtime=sourceRuntime({overrides:{
    "react":{useCallback:fn=>fn},
    "@tanstack/react-query":{useQueryClient:()=>client,useMutation:()=>({mutateAsync:async()=>{}})},
    "../auth/AuthSessionProvider":{useAuthSessionController:()=>({context:{global_id:owner}}),useAuthOwnerGlobalId:()=>owner},
    "../lib/adminViewState":sessionView,"./adminViewState":sessionView,
    "../lib/auth-session":{getAuthSessionRevision:()=>1},
    "../lib/queryClient":{FAST_READ_MS:60_000},
    "../lib/api/generated/adminSeams":{ADMIN_REPORTS_OVERVIEW_PATH:"/admin/reports/overview",ADMIN_HUB_LINKS_PATH:"/admin/hub/links",ADMIN_TASKS_PATH:"/admin/tasks/"},
    "../services/adminLinked.service":{readAdminDisplay:async(id,p,fn)=>fn(),adminLinkedRequest:async()=>({calls:++calls})}
  }});
  const request=runtime.load("queries/useAdminLinkedTransport.ts").useAdminLinkedTransport();
  try{
    const p="/admin/panels/?global_id="+owner+"&limit=20";
    await request(p,"GET",{},"page");await request(p,"GET",{},"page");assert.equal(calls,2);
    await request(p+"&is_active=true","GET",{},"page");assert.equal(calls,3);
    await request(p,"GET",{},"display-refresh");assert.equal(calls,4);
    await request(p,"GET");assert.equal(calls,5);
    await client.invalidateQueries({queryKey:["admin-linked"]});await request(p,"GET",{},"page");assert.equal(calls,6);
    for(const path of ["/admin/panels/123","/api/health/runtime","/admin/observability/health"]){
      const n=calls;await request(path,"GET",{},"page");await request(path,"GET",{},"page");assert.equal(calls,n+2);
    }
  }finally{client.clear();}
});

test("collapsed technical diagnosis does not request runtime posture until opened",()=>{
  const read=p=>readFileSync(new URL("../../../frontend/src/"+p,import.meta.url),"utf8");
  const shell=read("components/admin/AdminTechnicalDiagnosticsEvidence.tsx");
  assert.match(shell,/useState\(false\)/);
  assert.match(shell,/onToggle=\{\(event\) => setOpen\(event.currentTarget.open\)\}/);
  assert.match(shell,/<AdminRuntimePosturePanel active=\{open\} \/>/);
  const panel=read("components/admin/AdminRuntimePosturePanel.tsx");
  const guard=panel.match(/useEffect\(\(\) => \{\s*if \(([^)]+)\) \{/);
  assert.ok(guard);
  const blocked=new Function("active","ctx","owner","proof",`return ${guard[1]};`);
  assert.equal(blocked(false,{isAdmin:true},"owner",{}),true);
  assert.equal(blocked(true,{isAdmin:false},"owner",{}),true);
  assert.equal(blocked(true,{isAdmin:true},null,{}),true);
  assert.equal(blocked(true,{isAdmin:true},"owner",null),true);
  assert.equal(blocked(true,{isAdmin:true},"owner",{}),false);
  assert.match(panel,/if \(!active[\s\S]*?return;[\s\S]*?request<unknown>\("\/admin\/observability\/health", "GET", \{\}, "live"\)/);
  assert.equal((panel.match(/request<unknown>\("\/admin\/observability\/health"/g)||[]).length,1);
  assert.doesNotMatch(panel,/setInterval\(/);
  const panels=read("pages/admin/panels.tsx");
  assert.match(panels,/seenCursors.has\(cursor\)/);
  assert.match(panels,/searchPanels\(undefined, remembered, "page"\)/);
  assert.match(panels,/adminApiRequest<PanelsOut>\(`\$\{ADMIN_PANELS_PATH\}\?\$\{params\.toString\(\)\}`, "GET", \{\}, readMode\)/);
  assert.match(panels,/ADMIN_PANELS_PANEL_ID_PATH\.replace\("\{panel_id\}", panelId\)/);
  assert.match(panels,/adminApiRequest<PanelsOut \| PanelItem>\(path, "GET"\)/);
  assert.match(panels,/if \(previous\) void searchPanels\(undefined, previous\.term\)/);
});

test("Demand-driven page reads respect failures on tab switches and retry after expiry", async () => {
  const {createEfhcQueryClient, pageEntryOptions} = sourceRuntime().load("lib/queryClient.ts");
  for (const [queryKey, interval] of [[["wallets_me",owner],60_000],[["browser-shop","profile","handoff",owner,1],60_000]]) {
    const client=createEfhcQueryClient();
    let attempts=0;
    const options = enabled => ({
      queryKey, ...pageEntryOptions(enabled),
      queryFn:async()=>{ if (++attempts===1) throw Error("down"); return attempts; },
    });
    const observer=new QueryObserver(client,options(false));
    const unsubscribe=observer.subscribe(()=>{});
    try {
      assert.equal(attempts,0);
      observer.setOptions(options(true));
      await nextTick();
      const query=client.getQueryCache().find({queryKey});
      assert.equal(query.state.status,"error");
      observer.setOptions(options(false));
      observer.setOptions(options(true));
      await nextTick();
      assert.equal(attempts,1);
      assert.equal(query.state.dataUpdatedAt,0);
      observer.setOptions(options(false));
      query.setState({errorUpdatedAt:Date.now()-interval-1});
      await nextTick();
      assert.equal(attempts,1);
      observer.setOptions(options(true));
      await nextTick();
      assert.equal(attempts,2);
      assert.equal(query.state.data,2);
      await client.invalidateQueries({queryKey});
      assert.equal(attempts,3);
    } finally { unsubscribe();client.clear(); }
  }
});

test("Expired failure cooldown plus a render never fetches until a new entry",async()=>{
  const {createEfhcQueryClient,pageEntryOptions}=sourceRuntime().load("lib/queryClient.ts");
  for (const [queryKey,interval] of [[["wallets_me",owner],60_000],[["browser-shop","profile","handoff",owner,1],60_000]]) {
    for (const cached of [false,true]) {
      const client=createEfhcQueryClient();
      const stamp=cached ? Date.now()-2*interval : 0;
      if(cached) client.setQueryData(queryKey,"old",{updatedAt:stamp});
      let requests=0;
      const options=()=>({queryKey,...pageEntryOptions(true),queryFn:async()=>{
        if(++requests===1) throw Error("503");
        return "new";
      }});
      const observer=new QueryObserver(client,options());
      const stop=observer.subscribe(()=>{});
      try {
        await nextTick();
        const query=client.getQueryCache().find({queryKey});
        assert.equal(query.state.status,"error");
        observer.setOptions(options());
        query.setState({errorUpdatedAt:Date.now()-interval-1});
        for(let i=0;i<4;i++) observer.setOptions(options());
        await nextTick();
        assert.equal(requests,1);
        assert.equal(query.state.dataUpdatedAt,stamp);
        observer.setOptions({...options(),enabled:false});
        observer.setOptions(options());
        await nextTick();
        assert.equal(requests,2);
        assert.equal(query.state.data,"new");
      } finally {stop();client.clear();}
    }
  }
});

test("Confirmed wallet changes override failed reads only for the requested owner and view",async()=>{
  const {createEfhcQueryClient,pageEntryOptions}=sourceRuntime().load("lib/queryClient.ts");
  for(const visible of [true,false]){
    const client=createEfhcQueryClient();
    const queryKey=["wallets_me",owner],stamp=Date.now()-61_000;
    client.setQueryData(queryKey,["91"],{updatedAt:stamp});
    let requests=0;
    const options=enabled=>({queryKey,...pageEntryOptions(enabled),queryFn:async()=>{
      if(++requests===1) throw Error("503");
      return [];
    }});
    const observer=new QueryObserver(client,options(true));
    const stop=observer.subscribe(()=>{});
    try {
      await nextTick();
      const failed=client.getQueryState(queryKey);
      assert.equal(failed.status,"error");
      assert.equal(failed.dataUpdatedAt,stamp);
      observer.setOptions(options(visible));
      await client.invalidateQueries({queryKey:["wallets_me","1234567890"]});
      assert.equal(requests,1);
      await client.invalidateQueries({queryKey});
      assert.equal(requests,visible?2:1);
      if(!visible){
        stop();
        const next=new QueryObserver(client,options(true));
        const leave=next.subscribe(()=>{});
        try {await nextTick();} finally {leave();}
      }
      assert.equal(requests,2);
      assert.deepEqual(client.getQueryData(queryKey),[]);
    } finally {stop();client.clear();}
  }
});

test("Owner boundaries discard private in-memory displays without persisting them or dropping payment state",async()=>{
  for (const action of ["clear","switch","logout"]) {
    const h=sourceRuntime();
    const {createEfhcQueryClient,activateUserDataOwner,forgetSignedOutUser}=h.load("lib/queryClient.ts");
    const client=createEfhcQueryClient();
    const other="0000000089";
    activateUserDataOwner(client,owner,false);
    const keys=[["wallets_me",owner],["accountBalance",owner],["profile","unified-history",owner],
      ["skins","mine",owner],["shop-launcher","truth",owner,1],
      ["browser-shop","bootstrap","handoff",owner,1],["browser-shop","profile","handoff",owner,1]];
    const keep=[["browser-shop","catalog"],["browser-shop","intent-status","handoff","1"],["wallets_me",other]];
    try {
      for(const key of [...keys,...keep])client.setQueryData(key,{value:"memoryOnly"});
      assert.doesNotMatch(JSON.stringify([...h.storage,...h.session]),/memoryOnly|handoff/);
      if(action==="clear")await h.load("lib/userDataCache.ts").clearUserDisplaySnapshots(client);
      if(action==="logout")forgetSignedOutUser(client);
      if(action==="switch")activateUserDataOwner(client,other,false);
      for(const key of keys)assert.equal(client.getQueryData(key),undefined,action+" "+key[0]);
      for(const key of keep)assert.equal(client.getQueryData(key).value,"memoryOnly");
    } finally {client.clear();}
  }
});

test("Order recovery reads only the last successful purchase in this handoff and session",()=>{
  const client=new QueryClient();
  let revision=7, actor=owner;
  const runtime=sourceRuntime({overrides:{
    "@tanstack/react-query":{useQueryClient:()=>client,useMutation:options=>options},
    "../auth/AuthSessionProvider":{useAuthOwnerGlobalId:()=>actor},
    "../lib/auth-session":{getAuthSessionRevision:()=>revision},
    "../services/browserShop.service":{},
  }});
  const {useBrowserShopEfhcPurchase,useLatestShopPurchase}=runtime.load("queries/useBrowserShop.ts");
  try {
    const options=useBrowserShopEfhcPurchase("a");
    for(const [status,order_id] of [["success","1"],["success","2"],["error","3"]]){
      client.getMutationCache().build(client,options,{status,data:{order_id}});
    }
    assert.equal(useLatestShopPurchase("a",true).order_id,"2");
    assert.equal(useLatestShopPurchase("a",false),undefined);
    assert.equal(useLatestShopPurchase("b",true),undefined);
    actor="0000000089";
    assert.equal(useLatestShopPurchase("a",true),undefined);
    actor=owner;
    revision++;
    assert.equal(useLatestShopPurchase("a",true),undefined);
  } finally {client.clear();}
});

test("Optimistic wallet selection and rollback preserve the last successful read time",async()=>{
  const client=new QueryClient();
  const runtime=sourceRuntime({overrides:{
    "@tanstack/react-query":{useQueryClient:()=>client,useMutation:options=>options},
    "../auth/AuthSessionProvider":{useAuthOwnerGlobalId:()=>owner},
    "../services/profile.service":{},
  }});
  const {useProfileWalletActions}=runtime.load("queries/useProfile.ts");
  const key=["wallets_me",owner],stamp=Date.now()-42_000;
  try {
    client.setQueryData(key,{wallets:[{id:"5",is_primary:false}]},{updatedAt:stamp});
    const action=useProfileWalletActions();
    const context=await action.onMutate({kind:"make-primary",walletId:"5"});
    assert.equal(client.getQueryData(key).wallets[0].is_primary,true);
    assert.equal(client.getQueryState(key).dataUpdatedAt,stamp);
    action.onError(Error("failed"),null,context);
    assert.equal(client.getQueryData(key).wallets[0].is_primary,false);
    assert.equal(client.getQueryState(key).dataUpdatedAt,stamp);
    client.removeQueries({queryKey:key});
    action.onError(Error("late"),null,context);
    assert.equal(client.getQueryData(key),undefined);
  } finally {client.clear();}
});

test("One confirmed Shop payment signal invalidates the matching signed Header and active Balance journal, best effort",()=>{
  const h=sourceRuntime();
  const channels=new Set();
  let sends=0;
  class MockBroadcast {
    constructor(name){this.name=name;this.onmessage=null;channels.add(this);}
    postMessage(data){sends++;for(const other of channels){if(other!==this&&other.name===this.name)other.onmessage?.({data});}}
    close(){channels.delete(this);}
  }
  h.window.BroadcastChannel=MockBroadcast;
  const {publishShopBalanceSignal,subscribeShopBalanceSignal}=h.load("lib/shopBalanceSignal.ts");
  let active=true, refreshed=0, other=0;
  const stop=subscribeShopBalanceSignal(owner,()=>refreshed++,()=>active);
  const stopOther=subscribeShopBalanceSignal("0000000089",()=>other++,()=>true);
  try{
    publishShopBalanceSignal(owner,"601");
    publishShopBalanceSignal(owner,"601");
    assert.deepEqual([sends,refreshed,other],[1,1,0]);
    active=false;
    publishShopBalanceSignal(owner,"602");
    active=true;
    publishShopBalanceSignal(owner,"602");
    assert.deepEqual([sends,refreshed,other],[2,1,0],"hidden signal is not retried");
    publishShopBalanceSignal("0000000000","603");
    publishShopBalanceSignal(owner,"invalid");
    assert.equal(sends,2);
    stop();
    publishShopBalanceSignal(owner,"603");
    assert.deepEqual([sends,refreshed,other],[3,1,0]);
  }finally{stop();stopOther();}
  const profile=readFileSync(new URL("../../../frontend/src/features/profile/WebProfilePage.tsx",import.meta.url),"utf8");
  assert.match(profile,/!hasSignedAccount \|\| !globalId \|\| !isBalanceTab/);
  assert.doesNotMatch(profile,/queryKeys\.account\.current\(globalId\), exact: true, refetchType: "active"/);
  const app=readFileSync(new URL("../../../frontend/src/pages/_app.tsx",import.meta.url),"utf8");
  const refresh=readFileSync(new URL("../../../frontend/src/queries/refreshConfirmedAccountBalance.ts",import.meta.url),"utf8");
  assert.match(app,/if \(isBrowserShop \|\| !globalId \|\| authSession\.status !== "authenticated"/);
  assert.match(app,/subscribeShopBalanceSignal\(globalId,[\s\S]*?refreshConfirmedAccountBalance\(accountQueryClient, globalId,/);
  assert.match(refresh,/const queryKey = queryKeys\.account\.current\(owner\)/);
  assert.match(refresh,/invalidateQueries\(\{ queryKey, exact: true, refetchType: "active" \}\)/);
  assert.match(profile,/queryKeys\.profile\.unifiedHistory\(globalId\), exact: true, refetchType: "active"/);
  assert.match(profile,/document\.visibilityState === "visible" && navigator\.onLine !== false/);
  const shop=readFileSync(new URL("../../../frontend/src/features/browser-shop/BrowserShopPage.tsx",import.meta.url),"utf8");
  assert.match(shop,/if \(!orderId \|\| !stillScoped\(\)\) return false;[\s\S]*?publishShopBalanceSignal\(owner, orderId\)/);
  assert.match(shop,/if \(!verifiedCheckoutOwner \|\| !scopedShopOwner\) return;[\s\S]*?state === "done" && statusQ\.data\?\.flow_truth\?\.order_id/);
});
