import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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
