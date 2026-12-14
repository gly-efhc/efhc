import test from "node:test";
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {sourceRuntime} from "../helpers/source-runtime.mjs";
const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json", import.meta.url));
const {QueryObserver} = require("@tanstack/react-query");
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
