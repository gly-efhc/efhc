import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const storageKey = /const KEY = "([^"]+)"/.exec(readFileSync(new URL("../../../frontend/src/lib/userDataCache.ts", import.meta.url), "utf8"))?.[1];
assert.ok(storageKey);
const owner = "8000000001", foreign = "8000000002";
const ranksKey = ["ranks", owner, "top"], summaryKey = ["ranks", owner, "my-plus-top"];
const snapshot_at = "2026-12-29T00:00:00Z";
const rank = global_id => ({global_id, total_generated_kwh: "0.00000000", rank_pos: 1, is_vip: false});
const validSummary = {snapshot_at, me: rank(owner), top: [], next_cursor: null};
const validPages = {pages: [{snapshot_at, items: [rank(foreign)], next_cursor: null}], pageParams: [null]};
const plain = value => JSON.parse(JSON.stringify(value));

function open(entries) {
  const raw = JSON.stringify({owner, entries: entries.map(([key,data])=>({key,data,updatedAt: 1}))});
  const storage = new Map([[storageKey+":"+owner,raw]]);
  const session = new Map([[storageKey,raw]]);
  const runtime = sourceRuntime({storage,session});
  const api = runtime.load("lib/queryClient.ts");
  const client = api.createEfhcQueryClient();
  api.activateUserDataOwner(client,owner,false);
  return {client,storage};
}

test("rank restore rejects malformed pages and foreign owner summary", () => {
  const {client} = open([
    [ranksKey,{pages:{items:[]}}],
    [summaryKey,{...validSummary,me:rank(foreign)}],
    [["ranks",foreign,"my-plus-top"],{...validSummary,me:rank(foreign)}],
  ]);
  try {
    assert.equal(client.getQueryData(ranksKey),undefined);
    assert.equal(client.getQueryData(summaryKey),undefined);
    assert.equal(client.getQueryData(["ranks",foreign,"my-plus-top"]),undefined);
  } finally {client.clear();}
});

test("valid rank pages survive and unknown disk fields never hydrate or persist", () => {
  const {client,storage} = open([
    [ranksKey,{...validPages,pages:[{...validPages.pages[0],synthetic_private:"canary"}]}],
    [summaryKey,{...validSummary,synthetic_private:"canary"}],
  ]);
  try {
    const restored = plain(client.getQueryData(ranksKey));
    assert.equal(restored.pages[0].items[0].global_id,foreign);
    assert.equal(restored.pages[0].synthetic_private,undefined);
    assert.deepEqual(plain(client.getQueryData(summaryKey)),validSummary);
    client.setQueryData(ranksKey,{pages:{items:[]}});
    assert.ok(!storage.get(storageKey+":"+owner).includes("synthetic_private"));
    const saved=JSON.parse(storage.get(storageKey+":"+owner)).entries.find(entry=>JSON.stringify(entry.key)===JSON.stringify(ranksKey));
    assert.deepEqual(saved.data,restored);
  } finally {client.clear();}
});
