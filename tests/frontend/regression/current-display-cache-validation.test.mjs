import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { sourceRuntime } from "../helpers/source-runtime.mjs";
const storageKey = /const KEY = "([^"]+)"/.exec(readFileSync(new URL("../../../frontend/src/lib/userDataCache.ts", import.meta.url), "utf8"))?.[1];
const owner = "8000000001";
const panelKey = ["panels",owner,"list","active","oldest"], referralsKey = ["referrals",owner,"list","active"];
const photoKey = ["profile",owner,"photo-sources"], taskKey = ["tasksMy",owner];
const panelPages = {pages:[{items:[],next_cursor:null,server_now_utc:"2026-12-29T00:00:00Z"}],pageParams:[null]};
const referralPages = {pages:[{items:[],next_cursor:null}],pageParams:[null]};
const photos = {items:[{provider:"telegram",avatar_url:"https://fixture.invalid/avatar.png",is_primary:true}]};
const tasks = [{id:"1",task_id:"2",status:"available",progress:{ad_views:1},bonus_efhc:"0.01000000",can_claim:false}];
const withGrant = [{...tasks[0],progress:{...tasks[0].progress,website_visit:{ticket:"synthetic-visit-secret"}}}];
const plain = data=>JSON.parse(JSON.stringify(data));

function open(entries) {
  const raw = JSON.stringify({owner,entries:entries.map(([key,data])=>({key,data,updatedAt:1}))});
  const storage = new Map([[storageKey+":"+owner,raw]]),session = new Map([[storageKey,raw]]);
  const runtime=sourceRuntime({storage,session});
  const api=runtime.load("lib/queryClient.ts"),client=api.createEfhcQueryClient();
  api.activateUserDataOwner(client,owner,false);
  return {client,storage};
}

test("malformed panel, referral, photo and task cache entries never hydrate",()=>{
  const {client}=open([[panelKey,{pages:{items:[]}}],[referralsKey,{pages:{items:[]}}],[photoKey,{items:{}}],[taskKey,{items:[]}]]);
  try {for(const key of [panelKey,referralsKey,photoKey,taskKey])assert.equal(client.getQueryData(key),undefined);}
  finally {client.clear();}
});

test("valid display caches survive, transient website grant only lives in memory",()=>{
  const {client,storage}=open([[panelKey,panelPages],[referralsKey,referralPages],[photoKey,photos],[taskKey,withGrant]]);
  try {
    for (const [key,data] of [[panelKey,panelPages],[referralsKey,referralPages],[photoKey,photos],[taskKey,tasks]]) {
      assert.deepEqual(plain(client.getQueryData(key)),data);
    }
    client.setQueryData(taskKey,withGrant);
    assert.deepEqual(plain(client.getQueryData(taskKey)),withGrant);
    const durable=storage.get(storageKey+":"+owner);
    assert.ok(!durable.includes("synthetic-visit-secret"));
    assert.deepEqual(JSON.parse(durable).entries.find(entry=>JSON.stringify(entry.key)===JSON.stringify(taskKey)).data,tasks);
  } finally {client.clear();}
});
