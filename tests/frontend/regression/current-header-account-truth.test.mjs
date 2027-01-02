import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import {fileURLToPath, pathToFileURL} from "node:url";
import path from "node:path";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const SRC = fileURLToPath(new URL('src/', process.env.EFHC_FRONTEND_TEST_ROOT ? pathToFileURL(process.env.EFHC_FRONTEND_TEST_ROOT.replace(/\/$/, '') + '/') : new URL('../../../frontend/',import.meta.url)));
const read = file => readFileSync(path.join(SRC, file), "utf8");
const owner = "0000000088";
const other = "0000000077";
const cached = (main="517.18000000", bonus="2.18000000", id=owner) => ({
  profile: {global_id:id, main_balance:main, bonus_balance:bonus, username:"owner"},
  panels: {active_count:2},
});
const confirmed = (main="392.04647293", bonus="0.00000000", id=owner) => ({
  global_id:id, main_balance:main, bonus_balance:bonus,
});

test("A stale PWA Header and Balance card are replaced by independent signed account truth",()=>{
  const h=sourceRuntime();
  const {overlayVerifiedAccountBalances: overlay}=h.load("lib/accountBalancePresentation.ts");
  const original=cached(), next=overlay(original,confirmed(),owner);
  assert.equal(next.profile.main_balance,"392.04647293");
  assert.equal(next.profile.bonus_balance,"0.00000000");
  assert.equal(next.profile.username,"owner");
  assert.equal(next.panels.active_count,2);
  assert.equal(original.profile.main_balance,"517.18000000");
});
test("A late or rehydrated sync snapshot cannot override independently verified account balances",()=>{
  const h=sourceRuntime(), {overlayVerifiedAccountBalances: overlay}=h.load("lib/accountBalancePresentation.ts");
  const fresh=cached("396.00000000","0.00000000");
  const presented=overlay(fresh,confirmed(),owner);
  assert.equal(presented.profile.main_balance,"392.04647293");
  assert.equal(presented.profile.bonus_balance,"0.00000000");
  assert.equal(fresh.profile.main_balance,"396.00000000");
});
test("Account verification blocks another owner, unauthenticated state and absent reads",()=>{
  const h=sourceRuntime(), {overlayVerifiedAccountBalances: overlay}=h.load("lib/accountBalancePresentation.ts");
  const original=cached();
  for(const [bal,id] of [[confirmed("1000","0",other),owner],[confirmed(),other],[confirmed(),null],[null,owner]]) {
    assert.equal(overlay(original,bal,id),original);
  }
});
test("GET /user/me parses nonnegative D8 financial truth and rejects invalid or misowned payloads",async()=>{
  let payload={...confirmed(),username:"ignored"};
  const h=sourceRuntime({overrides:{"../lib/api":{apiRequest:async(route,verb)=>{
    assert.equal(route,"/user/me");assert.equal(verb,"GET");return payload;
  }}}});
  const svc=h.load("services/accountBalance.service.ts");
  assert.equal((await svc.readCurrentAccountBalances()).main_balance,"392.04647293");
  payload={...confirmed(),bonus_balance:"not-a-number"};
  await assert.rejects(svc.readCurrentAccountBalances());
});
test("Authenticated owner GET inherits page-entry policy without replaying a mutation",async()=>{
  let calls=0;
  const options=[];
  const h=sourceRuntime({overrides:{
    "@tanstack/react-query":{useQuery:cfg=>{options.push(cfg);return cfg;}},
    "../auth/AuthSessionProvider":{
      useAuthOwnerGlobalId:()=>owner,
      useAuthSessionController:()=>({status:"authenticated"}),
    },
    "../services/accountBalance.service":{readCurrentAccountBalances:async()=>{
      calls++;return confirmed();
    }},
  }});
  const hook=h.load("hooks/useCurrentAccountBalances.ts").useCurrentAccountBalances();
  assert.equal(hook.enabled,true);
  assert.equal(hook.refetchOnMount,undefined);
  assert.equal(hook.refetchOnWindowFocus,undefined);
  assert.equal(hook.refetchOnReconnect,undefined);
  assert.equal(hook.refetchInterval,undefined);
  assert.equal((await hook.queryFn({signal:undefined})).main_balance,"392.04647293");
  assert.equal(calls,1);
  assert.deepEqual([...hook.queryKey],["accountBalance",owner]);
  const app=read("pages/_app.tsx");
  assert.match(app,/overlayVerifiedAccountBalances\(/);
  // The Energy-only receipt timestamp may reach the page component, but
  // never determines which signed monetary balance takes precedence.
  assert.doesNotMatch(app,/currentAccountBalances\\.dataUpdatedAt/);
  const monetaryOverlay = app.slice(app.indexOf("const visibleSnap = useMemo("),
    app.indexOf("const snapshotMode =", app.indexOf("const visibleSnap = useMemo(")));
  assert.ok(monetaryOverlay.includes('currentAccountBalances.data'), "signed account balances remain authoritative");
  assert.doesNotMatch(monetaryOverlay,/snapshotUpdatedAt|dataUpdatedAt/);
  const snapshotHook=read("hooks/useSnapshot.ts");
  assert.doesNotMatch(snapshotHook,/refetchOnMount: "always"|refetchOnWindowFocus: "always"|refetchOnReconnect: "always"|refetchInterval:/);
  assert.match(app,/refreshStalePageQueries\(queryClient,\s*router\.pathname\)/);
  assert.match(app,/const visibleSnap = useMemo\(/);
  const layout=read("components/Layout.tsx");
  assert.match(layout,/mainBalance=\{props\.snapshot\?\.profile\?\.main_balance/);
  assert.match(layout,/bonusBalance=\{props\.snapshot\?\.profile\?\.bonus_balance/);
  const profile=read("features/profile/WebProfilePage.tsx");
  assert.match(profile,/const main = readAmount\(profile\.main_balance\)/);
  assert.match(profile,/const bonus = readAmount\(profile\.bonus_balance\)/);
});
test("Authenticated GET is not persisted as historical monetary balance; local activity cannot refetch it",()=>{
  const cache=read("lib/userDataCache.ts"),activity=read("lib/frontendActivity.ts");
  assert.doesNotMatch(cache,/RESOURCES = new Set\([^\n]*"accountBalance"/);
  assert.doesNotMatch(activity,/refetchQueries|invalidateQueries/);
  assert.match(activity,/efhc:local-activity/);
  assert.match(read("queries/usePanels.ts"),/queryKeys\.account\.current\(globalId\)/);
  assert.match(read("queries/useExchange.ts"),/queryKeys\.account\.current\(globalId\)/);
});


test("Manual Refresh revalidates signed account balances and energy without a financial mutation", () => {
  const source = read("hooks/useSnapshot.ts");
  const refresh = source.slice(source.indexOf("const refresh = () =>"), source.indexOf("return {", source.indexOf("const refresh = () =>")));
  assert.match(refresh, /queryKeys\.account\.current\(globalId\)/);
  assert.match(refresh, /queryKeys\.exchange\.preview\(globalId\)/);
  assert.match(refresh, /refetchType: "active"/);
  assert.doesNotMatch(refresh, /mutate|POST|sendTransaction/);
});
test("Shop EFHC payment success revalidates account and snapshot without a second payment", async () => {
  const invalidations = [];
  let success;
  const h = sourceRuntime({overrides: {
    "@tanstack/react-query": {
      useMutation: option => { success = option.onSuccess; return option; },
      useQueryClient: () => ({invalidateQueries: options => {
        invalidations.push(options);
        return options.queryKey[0] === "accountBalance" ? Promise.reject(new Error("read offline")) : Promise.resolve();
      }}),
    },
    "../auth/AuthSessionProvider": { useAuthOwnerGlobalId: () => owner },
    "../services/browserShop.service": {
      createBrowserShopAccessKey: () => {},
      createBrowserShopIntent: () => {},
      getBrowserShopBootstrap: () => {},
      getBrowserShopCatalog: () => {},
      getBrowserShopIntentStatus: () => {},
      getBrowserShopProfile: () => {},
      purchaseBrowserShopWithEfhc: () => {},
    },
  }});
  h.load("queries/useBrowserShop.ts").useBrowserShopEfhcPurchase();
  await assert.doesNotReject(success());
  assert.deepEqual(invalidations.map(x => x.queryKey[0]), ["browser-shop","accountBalance","syncSnapshot"]);
  assert.equal(invalidations[1].queryKey[1], owner);
});


test("Confirmed operation cancels a stale signed read and refreshes only the same owner's account key", async () => {
  let revision = 7, signed = true, active = true;
  const events = [];
  const h = sourceRuntime({overrides:{
    "../lib/auth-session":{
      getAuthSessionRevision:()=>revision,
      getAuthAuthorizationHeader:()=>signed ? "Bearer fixture" : null,
    },
  }});
  const {refreshConfirmedAccountBalance: refresh} = h.load("queries/refreshConfirmedAccountBalance.ts");
  const client = {
    cancelQueries:async opts=>{events.push(["cancel",opts]);},
    invalidateQueries:async opts=>{events.push(["invalidate",opts]);},
  };
  const current=()=>active;
  await refresh(client,owner,7,current);
  assert.deepEqual(events.map(([stage,options])=>[stage,[...options.queryKey],options.exact,options.refetchType]),
    [["cancel",["accountBalance",owner],true,undefined],
      ["invalidate",["accountBalance",owner],true,"active"]]);
  events.length=0;
  active=false;
  await refresh(client,owner,7,current);
  active=true;signed=false;
  await refresh(client,owner,7,current);
  signed=true;
  await refresh(client,owner,6,current);
  await refresh(client,null,7,current);
  assert.equal(events.length,0);
  client.cancelQueries=async()=>{events.push(["cancel"]);revision++;};
  await refresh(client,owner,7,current);
  assert.deepEqual(events,[["cancel"]],"session change cancels old owner's refresh");
  client.cancelQueries=async()=>{};
  client.invalidateQueries=async()=>{throw new Error("offline");};
  await assert.doesNotReject(refresh(client,owner,revision,current));
});

test("Confirmed Shop balance signal is owner-scoped, deduplicated and consumed by persistent shell", () => {
  const h=sourceRuntime();
  const channels=[];
  h.window.BroadcastChannel=class {
    constructor(name){this.name=name;channels.push(this);}
    postMessage(data){
      for(const channel of channels) if(channel!==this && channel.name===this.name && !channel.closed)
        channel.onmessage?.({data});
    }
    close(){this.closed=true;}
  };
  const {publishShopBalanceSignal: publish,subscribeShopBalanceSignal: subscribe}=h.load("lib/shopBalanceSignal.ts");
  let received=0, forbidden=0, active=true;
  const stop=subscribe(owner,()=>received++,()=>active);
  const stopOther=subscribe(other,()=>forbidden++,()=>true);
  publish(owner,"101");publish(owner,"101");publish(owner,"invalid");
  assert.equal(received,1);assert.equal(forbidden,0);
  active=false;
  publish(owner,"102");
  active=true;publish(owner,"102");
  assert.equal(received,1);
  stop();publish(owner,"103");stopOther();
  assert.equal(received,1);
  const app=read("pages/_app.tsx");
  assert.match(app,/if \(isBrowserShop \|\| !globalId \|\| authSession\.status !== "authenticated"/);
  assert.match(app,/subscribeShopBalanceSignal\(globalId, \(\) => \{[\s\S]*?refreshConfirmedAccountBalance\(accountQueryClient, globalId,/);
  const profile=read("features/profile/WebProfilePage.tsx");
  const subscription=profile.slice(profile.indexOf("return subscribeShopBalanceSignal"),profile.indexOf("const profile = props.snap"));
  assert.match(subscription,/queryKeys\.profile\.unifiedHistory/);
  assert.doesNotMatch(subscription,/queryKeys\.account\.current/);
});

test("Only a verified paid journal grant emits the account refresh signal", async () => {
  let signals=0,free=false,accept=true,responseOk=true,revision=2,changeAfterGrant=false,delivery="telegram",paidMarker=true;
  const h=sourceRuntime({overrides:{
    "../lib/auth-session":{getAuthAuthorizationHeader:()=>"Bearer fixture",getAuthSessionRevision:()=>revision},
    "../lib/api":{apiRequest:async()=>{throw Error("unexpected request");}},
    "../lib/idempotency":{newIdempotencyKey:()=>"fixture-key"},
    "../data/transport":{transportRawRequest:async(path,method)=>{
      if(method==="GET") return {ok:true,json:async()=>({
        free,amount_efhc:free?"0.00000000":"1.00000000",
        next_free_at:free?null:"2027-02-01T00:00:00Z",
      })};
      assert.match(path,/export-ticket/);
      if(changeAfterGrant) revision++;
      return {ok:responseOk,headers:{get:()=>"application/json"},url:"https://fixture/api/profile/history/export-ticket",
        json:async()=> delivery==="telegram" ? {delivery:"telegram",filename:"EFHC_all_2027-01-02.xlsx",paid:paidMarker} :
          {ticket:"A".repeat(43),filename:"EFHC_all_2027-01-02.xlsx",paid:paidMarker}};
    }},
    "../lib/preparedFileDownload":{
      runPreparedDownload:async(_key,current,prepare)=>{
        const result=await prepare(delivery);
        if(!result || !current()) return "session_changed";
        return delivery==="telegram"?"telegram_sent":"requested";
      },
      verifyPreparedResponseOrigin:()=>{},
      preparedDownloadUrl:()=>new URL("https://fixture/download"),
      journalExportErrorCode:()=>null,
    },
  }});
  const svc=h.load("services/profile.service.ts");
  const download=()=>svc.downloadProfileHistoryExport("xlsx","all",async()=>accept,()=>signals++);
  assert.equal(await download(),"telegram_sent");assert.equal(signals,1);
  delivery="browser";
  assert.equal(await download(),"requested");assert.equal(signals,2);
  paidMarker=false;
  assert.equal(await download(),"requested");assert.equal(signals,2,"quota boundary grant was actually free");
  paidMarker=undefined;
  assert.equal(await download(),"requested");assert.equal(signals,2,"legacy grant does not prove debit");
  free=true;paidMarker=false;
  assert.equal(await download(),"requested");assert.equal(signals,2);
  free=false;accept=false;paidMarker=true;
  assert.equal(await download(),"cancelled");assert.equal(signals,2);
  accept=true;responseOk=false;
  await assert.rejects(download());assert.equal(signals,2);
  responseOk=true;changeAfterGrant=true;
  assert.equal(await download(),"session_changed");assert.equal(signals,2);
  assert.match(read("queries/useProfile.ts"),/downloadProfileHistoryExport\(format, category, confirmPayment,[\s\S]*?refreshConfirmedAccountBalance\(queryClient, globalId, revision\)/);
});


test("Actual QueryClient active Header observer replaces only same-owner stale balance with one read", async () => {
  const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES ||
    new URL("../../../frontend/package.json",import.meta.url));
  const {QueryClient,QueryObserver}=require("@tanstack/react-query");
  const client=new QueryClient({defaultOptions:{queries:{retry:false,staleTime:Infinity}}});
  const key=["accountBalance",owner];
  const foreign=["accountBalance",other];
  client.setQueryData(key,confirmed("100.00000000","0.00000000"));
  client.setQueryData(foreign,confirmed("99.00000000","0.00000000",other));
  let calls=0;
  const observer=new QueryObserver(client,{queryKey:key,
    queryFn:async()=>{calls++;return confirmed("200.00000000","0.00000000");}});
  const stop=observer.subscribe(()=>{});
  try {
    assert.equal(calls,0,"cached view starts without a redundant read");
    const h=sourceRuntime({overrides:{"../lib/auth-session":{
      getAuthSessionRevision:()=>7,getAuthAuthorizationHeader:()=>"Bearer fixture",
    }}});
    await h.load("queries/refreshConfirmedAccountBalance.ts").refreshConfirmedAccountBalance(client,owner,7);
    assert.equal(calls,1);
    assert.equal(observer.getCurrentResult().data.main_balance,"200.00000000");
    assert.equal(client.getQueryData(foreign).main_balance,"99.00000000");
    assert.equal(h.load("lib/accountBalancePresentation.ts").overlayVerifiedAccountBalances(
      cached(),observer.getCurrentResult().data,owner).profile.main_balance,"200.00000000");
  } finally {stop();client.clear();}
});
