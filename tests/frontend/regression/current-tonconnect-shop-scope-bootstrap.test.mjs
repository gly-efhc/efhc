import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadTestModule } from "../helpers/test-compiler.mjs";

const launch = loadTestModule(new URL(
  "../../../frontend/src/lib/wallet-provider/nativeWalletSessionLaunch.ts", import.meta.url));
const shop = loadTestModule(new URL(
  "../../../frontend/src/lib/wallet-provider/shopWalletSessionScope.ts", import.meta.url));
const OWNER = "0000000123", OTHER = "0000000124";
const raw = n => "0:" + n.toString(16).padStart(64, "0");
const observation = (slotId, n) => ({ slotId, address: raw(n), connected: true, chain: "-239" });
function memory() {
  const values = new Map();
  return {
    values,
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  };
}

test("fresh-tab durable restoration candidate uses only verified owner's recorded recency", async () => {
  const local = memory(), session = memory();
  let scope = { globalId: OWNER, revision: "native-1" };
  const options = {
    scope, currentScope: () => scope,
    local, session, bindings: new Set([raw(1), raw(2)]),
    exclusive: async (_, action) => action(),
  };
  const registry = launch.createNativeWalletRegistry(options);
  await registry.recordVerified(observation("legacy", 1));
  const next = await registry.reserveEmptySlot();
  await registry.recordVerified(observation(next.id, 2));
  assert.equal(launch.readNativeWalletLaunch(session), null, "no per-tab hint on fresh tab");
  assert.equal(launch.durableWalletLaunch(options).slotId, next.id);
  options.bindings.delete(raw(2));
  assert.equal(launch.durableWalletLaunch(options).slotId, "legacy");
  options.bindings.delete(raw(1));
  assert.equal(launch.durableWalletLaunch(options), null);
  scope = { globalId: OTHER, revision: "native-2" };
  assert.equal(launch.durableWalletLaunch(options), null);
});

test("verified signed Shop owner can restore its exact legacy candidate, not a foreign or stale scope", async () => {
  const local = memory(), session = memory();
  const proofScope = { globalId: OWNER, revision: "shop-authority" };
  const registry = launch.createNativeWalletRegistry({
    scope: proofScope, currentScope: () => proofScope,
    local, bindings: new Set([raw(1)]), exclusive: async (_, action) => action(),
  });
  await registry.recordVerified(observation("legacy", 1));
  let live = { owner: OWNER, revision: "shop-authority", verifiedAddresses: [raw(1)], stillCurrent: () => true };
  const options = {
    get scope() { return live; }, currentScope: () => live,
    request: "discover", manifestUrl: "https://fixture.invalid/tonconnect-manifest.json",
    local, session, currentObservation: () => observation("legacy", 1),
  };
  const boot = shop.buildShopWalletBoot(options);
  assert.equal(boot.kind, "shop");
  assert.equal(boot.launch.slotId, "legacy");
  assert.equal(boot.connector, null, "official original storage path");
  assert.equal(boot.stillCurrent(), true);
  live = { ...live, stillCurrent: () => false };
  assert.equal(boot.stillCurrent(), false);
  assert.equal(shop.buildShopWalletBoot(options), null);
  live = { owner: OTHER, revision: "other", verifiedAddresses: [raw(1)], stillCurrent: () => true };
  assert.equal(shop.buildShopWalletBoot(options), null);
  assert.equal(await boot.recordObserved(observation("legacy", 1)), false);
  assert.equal(launch.readNativeWalletLaunch(session), null);
});

test("existing scope hint cannot authorize an address that signed Shop profile has not verified", async () => {
  const local = memory(), session = memory();
  const proofScope = { globalId: OWNER, revision: "shop-1" };
  const registry = launch.createNativeWalletRegistry({
    scope: proofScope, currentScope: () => proofScope,
    local, bindings: new Set([raw(1)]), exclusive: async (_, action) => action(),
  });
  await registry.recordVerified(observation("legacy", 1));
  const live = { owner: OWNER, revision: "shop-1", verifiedAddresses: [raw(2)], stillCurrent: () => true };
  assert.equal(shop.buildShopWalletBoot({
    scope: live, currentScope: () => live,
    request: { owner: OWNER, slotId: "legacy", address: raw(1), mode: "active" },
    manifestUrl: "https://fixture.invalid/tonconnect-manifest.json",
    local, session, currentObservation: () => observation("legacy", 1),
  }), null);
});

test("public scope API available before SDK mount; page opts in and switch is review-only", () => {
  const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
  const provider = read("../../../frontend/src/lib/wallet-provider/WalletProvider.tsx");
  const context = read("../../../frontend/src/lib/wallet-provider/nativeWalletBootstrapContext.ts");
  assert.match(context, /export function useWalletSessionScope\(/);
  assert.match(provider, /shopScopedWalletEnabled\?: boolean/);
  assert.match(provider, /buildShopWalletBoot\(/);
  assert.match(provider, /const hydrated = clientHydrated && request !== undefined/);
  assert.match(provider, /<WalletProviderRuntime runtime=\{tonRuntime\}>[\s\S]*?\{props\.children\}\s*\{hydrated \? \(/);
  const selector = provider.slice(provider.indexOf("const selectRetainedWalletSession ="),
    provider.indexOf("const context = useMemo"));
  assert.match(selector, /actual\?\.address === address/);
  assert.match(selector, /requestNativeSelectWallet\(/);
  assert.match(selector, /"switch_reload_required"/);
  assert.doesNotMatch(selector, /sendTransaction\(|\.disconnect\(|location\.reload\(/);
});

test("signed Shop Add writes exact-scope empty slot without replacing legacy; stale grant cannot activate pending hint", async () => {
  const local = memory(), session = memory();
  const revision = "a".repeat(64);
  const authority = { globalId: OWNER, revision };
  const options = {
    scope: authority, currentScope: () => authority, local, session,
    bindings: new Set([raw(1)]), exclusive: async (_, action) => action(),
  };
  local.values.set("legacy-sdk-key-fixture", "keep");
  assert.equal(await launch.requestNativeAddWallet({
    ...options, currentWallet: observation("legacy", 1), shopRevision: revision,
  }), true);
  const hint = launch.readNativeWalletLaunch(session);
  assert.equal(hint.mode, "add");
  assert.equal(hint.address, null);
  assert.equal(hint.shopRevision, revision);
  assert.notEqual(hint.slotId, "legacy");
  const emptyStorage = launch.authorizeNativeWalletLaunch(hint, options);
  assert.ok(emptyStorage);
  assert.equal(await emptyStorage.getItem("legacy-sdk-key-fixture"), null);
  assert.equal(local.values.get("legacy-sdk-key-fixture"), "keep");
  const live = { owner: OWNER, revision: "b".repeat(64), verifiedAddresses: [raw(1)], stillCurrent: () => true };
  const boot = shop.buildShopWalletBoot({
    scope: live, currentScope: () => live, request: hint,
    manifestUrl: "https://fixture.invalid/tonconnect-manifest.json",
    local, session, currentObservation: () => null,
  });
  assert.equal(boot.launch.slotId, "legacy", "stale signed hint ignored; only independently verified durable recency");
  assert.equal(boot.connector, null);
  assert.equal(launch.createNativeWalletRegistry(options).list().length, 2);
  assert.equal(local.values.get("legacy-sdk-key-fixture"), "keep");
});

test("public Shop Add consumes only exact signed one-shot marker; official proof connect does not authorize payment", () => {
  const provider = readFileSync(new URL("../../../frontend/src/lib/wallet-provider/WalletProvider.tsx", import.meta.url), "utf8");
  const begin = provider.slice(provider.indexOf("const beginShopPaymentConnection = useCallback"),
    provider.indexOf("const connect = useCallback"));
  assert.match(begin, /assertScopedAuthority\(\)/);
  assert.match(begin, /marker\.mode !== "pending"/);
  assert.match(begin, /!proofPayload/);
  assert.match(begin, /marker\.shopRevision !== scopedContext\.shopRevision/);
  assert.doesNotMatch(begin, /\.disconnect\(|sendTransaction\(/);
  const add = provider.slice(provider.indexOf("const requestShopWalletAddition ="),
    provider.indexOf("const context = useMemo"));
  assert.match(add, /currentWallet: actual, shopRevision: live\.revision/);
  assert.match(add, /marker\.shopRevision !== live\.revision/);
  assert.match(add, /marker\.mode !== "add"/);
  assert.match(add, /mode: "pending"/);
  assert.doesNotMatch(add, /sendTransaction\(|\.disconnect\(|location\.reload\(/);
});
