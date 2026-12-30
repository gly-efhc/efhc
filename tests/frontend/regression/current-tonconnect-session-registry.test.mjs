import test from "node:test";
import assert from "node:assert/strict";
import { loadTestModule } from "../helpers/test-compiler.mjs";

const {
  WalletSessionRegistry,
  MAX_TONCONNECT_SESSIONS,
  LEGACY_TONCONNECT_SLOT,
} = loadTestModule(new URL(
  "../../../frontend/src/lib/wallet-provider/walletSessionRegistry.ts",
  import.meta.url,
));

const GIDA = "0000000321";
const GIDB = "0000000322";
const address = n => "0:" + n.toString(16).padStart(64, "0");
const observation = (slot, n, patch = {}) => ({
  slotId: slot.id, address: address(n), chain: "-239", connected: true, ...patch,
});

function setup() {
  const values = new Map();
  const operations = [];
  let next = 0;
  let pending = Promise.resolve();
  let scope = { globalId: GIDA, revision: "a1" };
  const bindings = new Map([
    [GIDA, new Set(Array.from({ length: 10 }, (_, i) => address(i + 1)))],
    [GIDB, new Set([address(20)])],
  ]);
  const storage = {
    getItem(key) {
      operations.push(["get", key]);
      return values.get(key) ?? null;
    },
    setItem(key, value) {
      operations.push(["set", key]);
      values.set(key, value);
    },
    removeItem(key) {
      operations.push(["remove", key]);
      values.delete(key);
    },
  };
  const deps = {
    storage,
    currentScope: () => scope,
    isVerifiedBinding: candidate => bindings.get(scope?.globalId)?.has(candidate) ?? false,
    exclusive(name, action) {
      assert.equal(name, "efhc.tonconnect.sessions.registry");
      const result = pending.then(action);
      pending = result.catch(() => {});
      return result;
    },
    newId: () => "00000000-0000-4000-8000-" + (++next).toString(16).padStart(12, "0"),
  };
  return {
    values, operations, storage, deps, bindings,
    registry: () => new WalletSessionRegistry(scope, deps),
    change: nextScope => { scope = nextScope; },
  };
}

test("five-slot limit is serialized across same-scope registries, pending counts and overflow is not evicted", async () => {
  const h = setup();
  const registries = [h.registry(), h.registry()];
  const results = await Promise.allSettled(
    Array.from({ length: MAX_TONCONNECT_SESSIONS + 1 }, (_, i) =>
      registries[i % 2].reserveEmptySlot()),
  );
  assert.equal(results.filter(r => r.status === "fulfilled").length, 5);
  assert.equal(results.filter(r => r.status === "rejected").length, 1);
  assert.match(results.find(r => r.status === "rejected").reason.message,
    /TONCONNECT_SESSION_LIMIT/);
  const slots = registries[0].list();
  assert.equal(slots.length, 5);
  assert.equal(new Set(slots.map(slot => slot.id)).size, 5);
  assert.ok(slots.every(slot => slot.address === null));
  assert.equal(h.operations.filter(([op]) => op === "remove").length, 0);
});

test("legacy is counted only when claimed by matching official verified account; default SDK keys are untouched", async () => {
  const h = setup();
  h.values.set("opaque-original-sdk-key", "existing-private-fixture");
  const a = h.registry();
  assert.equal(a.canProbeLegacy(), true);
  await assert.rejects(a.recordVerified(observation({ id: LEGACY_TONCONNECT_SLOT }, 20)),
    /TONCONNECT_OBSERVATION_UNVERIFIED/);
  const legacy = await a.recordVerified(observation({ id: LEGACY_TONCONNECT_SLOT }, 1));
  assert.equal(legacy.id, LEGACY_TONCONNECT_SLOT);
  assert.equal(a.storageFor(legacy.id), undefined, "use official default storage");
  for (let i = 0; i < 4; i++) await a.reserveEmptySlot();
  await assert.rejects(a.reserveEmptySlot(), /TONCONNECT_SESSION_LIMIT/);
  h.change({ globalId: GIDB, revision: "b1" });
  const b = h.registry();
  assert.equal(b.canProbeLegacy(), false);
  await assert.rejects(b.recordVerified(observation({ id: LEGACY_TONCONNECT_SLOT }, 20)),
    /TONCONNECT_LEGACY_OWNER_CONFLICT/);
  assert.equal(b.list().length, 0);
  const another = await b.reserveEmptySlot();
  assert.ok(another.id !== LEGACY_TONCONNECT_SLOT);
  assert.equal(h.values.get("opaque-original-sdk-key"), "existing-private-fixture");
  assert.equal(h.operations.some(([, key]) => key === "opaque-original-sdk-key"), false);
});

test("opaque official IStorage operations are exact slot scoped, never copied, and stale authority cannot read/write", async () => {
  const h = setup();
  const registry = h.registry();
  const a = await registry.reserveEmptySlot();
  const b = await registry.reserveEmptySlot();
  const storeA = registry.storageFor(a.id);
  const storeB = registry.storageFor(b.id);
  await storeA.setItem("opaque-sdk-key", "fixture-A");
  await storeB.setItem("opaque-sdk-key", "fixture-B");
  assert.equal(await storeA.getItem("opaque-sdk-key"), "fixture-A");
  assert.equal(await storeB.getItem("opaque-sdk-key"), "fixture-B");
  await storeA.removeItem("opaque-sdk-key");
  assert.equal(await storeA.getItem("opaque-sdk-key"), null);
  assert.equal(await storeB.getItem("opaque-sdk-key"), "fixture-B");
  assert.equal([...h.values.entries()].filter(([key]) => key.includes(".index."))
    .some(([, value]) => value.includes("fixture-")), false);
  h.change({ globalId: GIDA, revision: "a2" });
  await assert.rejects(storeB.getItem("opaque-sdk-key"), /SCOPE_NOT_CURRENT/);
  await assert.rejects(storeB.setItem("opaque-sdk-key", "corrupt"), /SCOPE_NOT_CURRENT/);
  await assert.rejects(storeB.removeItem("opaque-sdk-key"), /SCOPE_NOT_CURRENT/);
  assert.throws(() => registry.list(), /SCOPE_NOT_CURRENT/);
  h.change({ globalId: GIDB, revision: "b1" });
  const other = h.registry();
  assert.throws(() => other.storageFor(b.id), /SLOT_UNKNOWN/);
  assert.equal([...h.values.values()].includes("fixture-B"), true);
});

test("last available chooses only matching live verified mainnet observations; restoration does not reorder", async () => {
  const h = setup();
  const r = h.registry();
  const a = await r.reserveEmptySlot();
  const b = await r.reserveEmptySlot();
  const oa = observation(a, 1);
  const ob = observation(b, 2);
  await r.recordVerified(oa);
  await r.recordVerified(ob);
  assert.equal(r.lastAvailable([oa, ob]).id, b.id);
  await r.recordVerified(oa); // SDK restore notification cannot change recency
  assert.equal(r.lastAvailable([oa, ob]).id, b.id);
  await r.select(oa);
  assert.equal(r.lastAvailable([ob, oa]).id, a.id);
  assert.equal(r.lastAvailable([ob, observation(a, 1, { connected: false })]).id, b.id);
  assert.equal(r.lastAvailable([observation(a, 1, { chain: "-3" })]), null);
  assert.equal(r.lastAvailable([observation(a, 2)]), null);
  await assert.rejects(r.select(observation(a, 2)), /SLOT_UNAVAILABLE/);
  await assert.rejects(r.recordVerified(observation(a, 3)), /SLOT_ADDRESS_CHANGED/);
  await assert.rejects(r.recordVerified(observation(a, 2)), /ADDRESS_ALREADY_REGISTERED/);
  const c = { id: "00000000-0000-4000-8000-000000000099" };
  assert.equal(r.lastAvailable([observation(c, 3)]), null);
  await assert.rejects(r.select(observation(c, 3)), /SLOT_UNAVAILABLE/);
  const restored = h.registry();
  assert.equal(restored.lastAvailable([oa, ob]).id, a.id);
  h.bindings.get(GIDA).delete(oa.address);
  assert.equal(restored.lastAvailable([oa, ob]).id, b.id);
  assert.throws(() => restored.storageFor(a.id), /BINDING_NOT_CURRENT/);
});

test("explicit metadata forgetting is targeted; SDK storage is not cleaned by the registry", async () => {
  const h = setup();
  const r = h.registry();
  const a = await r.reserveEmptySlot();
  const b = await r.reserveEmptySlot();
  const storeA = r.storageFor(a.id);
  const storeB = r.storageFor(b.id);
  await storeA.setItem("opaque-key", "fixture-A");
  await storeB.setItem("opaque-key", "fixture-B");
  const oa = observation(a, 1);
  await r.recordVerified(oa);
  await assert.rejects(r.forgetMetadata(a.id, oa.address, false), /DISCONNECT_UNCONFIRMED/);
  await assert.rejects(r.forgetMetadata(a.id, address(2), true), /SLOT_UNAVAILABLE/);
  assert.equal(r.list().length, 2);
  // Caller provides verified disconnect outcome. Only metadata removed.
  await r.forgetMetadata(a.id, oa.address, true);
  assert.equal(r.list().length, 1);
  assert.equal(r.list()[0].id, b.id);
  await assert.rejects(storeA.getItem("opaque-key"), /SLOT_UNKNOWN/);
  assert.equal(await storeB.getItem("opaque-key"), "fixture-B");
  assert.equal([...h.values.values()].includes("fixture-A"), true);
  assert.equal(h.operations.filter(([op]) => op === "remove").length, 0);
  const newSlot = await r.reserveEmptySlot();
  assert.notEqual(newSlot.id, a.id);
  assert.equal(await r.storageFor(newSlot.id).getItem("opaque-key"), null);
});

test("corrupt or foreign registry metadata fails closed without automatic storage deletion", async () => {
  const h = setup();
  const r = h.registry();
  const a = await r.reserveEmptySlot();
  const store = r.storageFor(a.id);
  await store.setItem("opaque-key", "keep-me");
  const indexKey = [...h.values.keys()].find(key => key.includes(".index."));
  const old = JSON.parse(h.values.get(indexKey));
  h.values.set(indexKey, JSON.stringify({ ...old, owner: GIDB }));
  assert.throws(() => r.list(), /REGISTRY_INVALID/);
  await assert.rejects(store.getItem("opaque-key"), /REGISTRY_INVALID/);
  await assert.rejects(r.reserveEmptySlot(), /REGISTRY_INVALID/);
  assert.equal([...h.values.values()].includes("keep-me"), true);
  assert.equal(h.operations.filter(([op]) => op === "remove").length, 0);
});

test("queued registry operation cannot commit after verified scope revision changes", async () => {
  const h = setup();
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  const deps = { ...h.deps, exclusive: async (_, action) => {
    await wait;
    return action();
  }};
  const registry = new WalletSessionRegistry({ globalId: GIDA, revision: "a1" }, deps);
  const mutation = registry.reserveEmptySlot();
  h.change({ globalId: GIDB, revision: "b1" });
  release();
  await assert.rejects(mutation, /SCOPE_NOT_CURRENT/);
  assert.equal(h.values.size, 0);
});
