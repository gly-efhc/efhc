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
    await refreshStalePageQueries(client);
    assert.equal(calls,1);
  } finally {stop();unsubscribe();client.clear();}
});

test("failed ordinary reads respect the retry interval on later entry", () => {
  const {isPageReadDue}=sourceRuntime().load("lib/queryClient.ts");
  const now=1_000_000;
  const state={dataUpdatedAt:0,errorUpdatedAt:now-5_000,isInvalidated:false,fetchStatus:"idle"};
  assert.equal(isPageReadDue({queryKey:["accountBalance",owner],state},now),false);
  assert.equal(isPageReadDue({queryKey:["accountBalance",owner],state:{...state,errorUpdatedAt:now-60_000}},now),true);
  assert.equal(isPageReadDue({queryKey:["accountBalance",owner],state:{...state,fetchStatus:"fetching"}},now),false);
});


test("ordinary USER hooks inherit the shared freshness policy and keep settlement separate", () => {
  const {pageReadFreshnessMs}=sourceRuntime().load("lib/queryClient.ts");
  for (const key of [
    ["referrals",owner,"list","active"],["tasksCatalog"],["tasksMy",owner],["tasksEarnings",owner],
    ["browser-shop","catalog"],["profile",owner,"avatar"],["profile",owner,"avatar-sources"],
    ["profile",owner,"photo-sources"],["profile",owner,"username"],["skins","mine",owner],["skins","catalog"],["skins","switcher",owner],
    ["ranks",owner,"my-plus-top"],["ranks",owner,"top"],["hub","links","public"],["hub","support-links"]
  ]) assert.equal(pageReadFreshnessMs(key),300_000,JSON.stringify(key));
  for (const name of ["useReferrals","useTasks","useProfile","useAvatarPreference","useSkins","useRanks","useHub","useSupport"]) {
    const source=readFileSync(new URL("../../../frontend/src/queries/"+name+".ts",import.meta.url),"utf8");
    assert.doesNotMatch(source,/staleTime:\s*(?:5|10|30|60)_000/);
  }
  const shop=readFileSync(new URL("../../../frontend/src/queries/useBrowserShop.ts",import.meta.url),"utf8");
  assert.doesNotMatch(shop.slice(shop.indexOf("export function useBrowserShopCatalog"),shop.indexOf("export function useBrowserShopProfile")),/staleTime:/);
  const settlement=shop.slice(shop.indexOf("export function useBrowserShopIntentStatus"),shop.indexOf("export function useBrowserShopCreateIntent"));
  assert.match(settlement,/refetchIntervalInBackground: true/);
  assert.match(settlement,/TERMINAL\.has\(raw\) \? false : 5_000/);
});

test("avatar source list is requested only by the editor or an active provider selection", () => {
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
      "../lib/avatarPreference":{ICON_FALLBACK:{kind:"icon"},resolveAvatar:()=>({kind:"icon"})}
    }});
    h.load("queries/useAvatarPreference.ts").useAvatarPreference(editor);
    assert.equal(enabled,expected,selection+":"+editor+":"+globalId);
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


test("Admin overview page reads share freshness only under a confirmed live view", async()=>{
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
    "../lib/api/generated/adminSeams":{ADMIN_REPORTS_OVERVIEW_PATH:path},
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
    assert.equal(calls,1);
    const key=[...adminLinkedKeys.request(path),owner,revision,epoch,"confirmed-display"];
    client.setQueryData(key,{old:true},{updatedAt:Date.now()-61_000});
    await request(path,"GET",{},"page");assert.equal(calls,2);
    await request(path,"GET");assert.equal(calls,3,"explicit fresh read is not delayed");
    await client.invalidateQueries({queryKey:adminLinkedKeys.all});
    await request(path,"GET",{},"page");assert.equal(calls,4);
    await request("/admin/access","GET",{},"page");await request("/admin/access","GET",{},"page");
    assert.equal(calls,6,"security reads never reuse the page snapshot");
    await request(path,"GET",{requestId:"trace"},"page");assert.equal(calls,7);
    view="readonly";await request(path,"GET",{},"page");assert.equal(calls,8);
    view="allowed";revision++;epoch++;request=useAdminLinkedTransport();
    await request(path,"GET",{},"page");assert.equal(calls,9,"new session cannot reuse the previous session snapshot");
  } finally {client.clear();}
});
