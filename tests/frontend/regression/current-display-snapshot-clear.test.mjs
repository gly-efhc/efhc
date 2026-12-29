import { loadTestModule } from "../helpers/test-compiler.mjs";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {sourceRuntime} from "../helpers/source-runtime.mjs";
const {clearPublicCatalogSnapshots, startPublicCatalogPersistence} = loadTestModule(new URL("../../../frontend/src/lib/publicCatalogPersistence.ts", import.meta.url));

function storageKeyFromOwner(file, constant) {
  const source = readFileSync(new URL("../../../frontend/src/lib/" + file, import.meta.url), "utf8");
  const match = source.match(new RegExp('^const ' + constant + ' = "([^"]+)";$', "m"));
  assert.ok(match, "Persistent storage key must come from its production owner");
  return match[1];
}
const catalogKey = storageKeyFromOwner("publicCatalogPersistence.ts", "STORAGE_KEY");

function storage() {
  const m = new Map();
  return { getItem: k => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: k => m.delete(k) };
}

test("Admin clears only display data and fences a pre-clear result", async t => {
  const h=sourceRuntime(), owner="0000000001";
  h.window.dispatchEvent=()=>true;
  const auth=h.load("lib/auth-session.ts"), view=h.load("lib/adminViewState.ts");
  const {readAdminDisplay,clearAdminDisplaySnapshots,legacyAdminReadCacheKey}=h.load("lib/adminReadCache.ts");
  auth.storeAuthSession({access_token:"A".repeat(64),token_type:"Bearer",expires_at:new Date(Date.now()+60_000).toISOString()});
  t.after(()=>auth.clearAuthSession());
  assert.equal(view.rememberAdminView(owner,view.captureAdminSession()),true);
  const localStorage=h.window.localStorage, adminKey=legacyAdminReadCacheKey+":"+owner;
  localStorage.setItem(adminKey,JSON.stringify({owner,values:{"/admin/ui":"old disk"}}));
  localStorage.setItem("admin-session", "keep");
  assert.equal(await readAdminDisplay(owner, "/admin/ui", async () => "initial"),"initial");
  let resolve;
  const stale = readAdminDisplay(owner, "/admin/ui", () => new Promise(r => { resolve = r; }));
  const rejection = assert.rejects(stale, /ADMIN_DISPLAY_CLEARED/);
  clearAdminDisplaySnapshots();
  resolve("must not persist");
  await rejection;
  assert.equal(localStorage.getItem(adminKey), null);
  assert.equal(localStorage.getItem("admin-session"), "keep");
  assert.ok(auth.readAuthSession());
  await assert.rejects(readAdminDisplay(owner,"/admin/ui",async()=>{throw Object.assign(Error("offline"),{status:503});}),/offline/);
  assert.equal(await readAdminDisplay(owner, "/admin/ui", async () => "fresh read permitted"),"fresh read permitted");
  assert.equal(await readAdminDisplay(owner,"/admin/ui",async()=>{throw Object.assign(Error("offline"),{status:503});}),"fresh read permitted");
  assert.equal(localStorage.getItem(adminKey),null,"New session-bound snapshots must not revive legacy disk data");
});

test("public clear is allowlisted, and queued persistence cannot resurrect removed queries", async () => {
  const localStorage = storage(), timers = [];
  globalThis.window = {localStorage, setTimeout: f => timers.push(f)};
  localStorage.setItem(catalogKey, "[]");
  localStorage.setItem("checkout-draft", "keep");
  const query = queryKey => ({queryKey, state: {status: "success", data: "snapshot", dataUpdatedAt: 1}});
  let qs = [["public-static", "x"], ["tasksCatalog"], ["browser-shop", "catalog"], ["browser-shop", "draft"], ["other"]].map(query);
  let listener;
  const client = {
    cancelQueries: async ({predicate}) => assert.equal(qs.filter(predicate).length, 3),
    removeQueries: ({predicate}) => {qs = qs.filter(q => !predicate(q));},
    getQueryCache: () => ({getAll: () => qs, subscribe: f => {listener = f;}}),
  };
  startPublicCatalogPersistence(client);
  listener({query: qs[0]});
  await clearPublicCatalogSnapshots(client);
  timers.forEach(f => f());
  assert.equal(localStorage.getItem(catalogKey), null);
  assert.equal(localStorage.getItem("checkout-draft"), "keep");
  assert.deepEqual(qs.map(q => q.queryKey), [["browser-shop", "draft"], ["other"]]);
});

test("USER clears only current-owner display queries and preserves identity marker", () => {
  const src = readFileSync(new URL("../../../frontend/src/lib/userDataCache.ts", import.meta.url), "utf8")
    .split("export function clearUserDisplaySnapshots")[1];
  assert.match(src, /userKey\(query.queryKey\) && query.queryKey\[1\] === owner/);
  assert.match(src, /JSON.stringify\(\{owner, entries: \[\]\}\)/);
  assert.match(src, /removeItem\(`\$\{KEY\}:\$\{owner\}`\)/);
  assert.doesNotMatch(src, /settingsOwner\s*=|cache.owner\s*=\s*null|forgetUserDataOnLogout|\.clear\(\)/);
});
