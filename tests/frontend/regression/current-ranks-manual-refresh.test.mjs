import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const owner = "0000000088";
const source = path => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");
const baseKey = ["ranks", owner, "my-plus-top"];
const topKey = ["ranks", owner, "top"];
const otherKey = ["panels", owner, "list", "active"];
const otherData = {pages:[{items:[],next_cursor:null,server_now_utc:"2026-12-27T14:00:00Z"}],pageParams:[null]};
const storageKey = path => /const KEY = "([^"]+)"/.exec(source(path))?.[1];
const keys = { cache: storageKey("lib/userDataCache.ts"), setting: storageKey("lib/settings.ts") + ":" + owner };
assert.ok(keys.cache && storageKey("lib/settings.ts"));
const rankMe = rank_pos => ({global_id: owner, rank_pos, total_generated_kwh: "0.00000000", is_vip: false});
const fresh = { snapshot_at: "2026-12-27T15:00:00Z", me: rankMe(4), top: [], next_cursor: "new-cursor" };
const old = {snapshot_at: "2026-12-27T14:00:00Z", me: rankMe(9), top: [], next_cursor: "old-cursor"};
const oldPages = {pages:[{snapshot_at:old.snapshot_at,items:[],next_cursor:null}],pageParams:["old-cursor"]};
const plain = value => JSON.parse(JSON.stringify(value));

async function fixture() {
  const {sourceRuntime} = await import("../helpers/source-runtime.mjs");
  const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json", import.meta.url));
  const rq = require("@tanstack/react-query");
  let client, requests = 0, failed = false;
  const storage = new Map([[keys.setting,JSON.stringify({color_theme_id:"CT-08",interface_variants:{KG:"KG-04"}})]]), session = new Map();
  const runtime = sourceRuntime({storage,session,overrides:{
    // The source-runtime fixture calls a hook without mounting React.
    // Keep the actual QueryClient and callback body; only memoization is a
    // renderer concern, as with the existing useQueryClient override.
    "react": {...require("react"),useCallback:(callback)=>callback},
    "@tanstack/react-query": {...rq,useQueryClient:()=>client},
    "../auth/AuthSessionProvider": {useAuthOwnerGlobalId:()=>owner},
    "../services/ranks.service": {...sourceRuntime().load("services/ranks.service.ts"),getMyRankWithTop:async()=>{requests++;if(failed)throw Error("read failed");return fresh;}},
  }});
  client = new rq.QueryClient({defaultOptions:{queries:{retry:false,staleTime:300_000}}});
  const cache=runtime.load("lib/userDataCache.ts");
  cache.startUserDataPersistence(client);
  cache.activateUserCache(client,owner,false);
  client.setQueryData(baseKey,old);
  client.setQueryData(topKey,oldPages);
  client.setQueryData(otherKey,otherData);
  const refresh=runtime.load("queries/useRanks.ts").useRefreshRanks(owner);
  return {client,refresh,storage,session,requests:()=>requests,fail:()=>{failed=true;}};
}

test("manual ranking refresh reads a fresh snapshot and removes obsolete rank pagination in memory and durable cache",async()=>{
  assert.match(source("queries/useRanks.ts"),/fetchQuery\(/);
  assert.match(source("lib/userDataCache.ts"),/discardRankTopSnapshot/);
  const f=await fixture();
  try {
    await f.refresh();
    assert.equal(f.requests(),1);
    assert.deepEqual(plain(f.client.getQueryData(baseKey)),fresh);
    assert.equal(f.client.getQueryData(topKey),undefined);
    for(const raw of [f.storage.get(keys.cache+":"+owner),f.session.get(keys.cache)]) {
      const entries=JSON.parse(raw).entries;
      assert.equal(entries.some(e=>JSON.stringify(e.key)===JSON.stringify(topKey)),false);
      assert.deepEqual(entries.find(e=>JSON.stringify(e.key)===JSON.stringify(baseKey)).data,fresh);
    }
    f.client.setQueryData(topKey,oldPages);
    f.fail();
    await assert.rejects(f.refresh(),/read failed/);
    assert.deepEqual(plain(f.client.getQueryData(baseKey)),fresh);
    assert.deepEqual(plain(f.client.getQueryData(topKey)),oldPages);
  } finally { f.client.clear(); }
});

test("refresh preserves other owner data and preferences and refreshes the selected ranking mode only",async()=>{
  const page=source("pages/ranks.tsx");
  assert.match(page,/refreshRanks\(focusMode \? refreshFocusedContext : undefined\)/);
  assert.match(page,/page\.snapshot_at === rankQ\.data\?\.snapshot_at/);
  assert.match(page,/const refreshFocusedContext = useCallback\(async \(\) => \{[\s\S]*?setFocusedContext\(context\.items\)[\s\S]*?setContextSnapshot\(context\.snapshot_at\)/);
  const f=await fixture();
  try {
    let contexts=0;
    await f.refresh();
    assert.equal(contexts,0);
    await f.refresh(async()=>{contexts++;});
    assert.equal(contexts,1);
    assert.deepEqual(plain(f.client.getQueryData(otherKey)),otherData);
    assert.equal(f.storage.get(keys.setting),JSON.stringify({color_theme_id:"CT-08",interface_variants:{KG:"KG-04"}}));
    assert.equal(JSON.parse(f.storage.get(keys.cache+":"+owner)).entries.some(e=>JSON.stringify(e.key)===JSON.stringify(otherKey)),true);
  } finally { f.client.clear(); }
});
