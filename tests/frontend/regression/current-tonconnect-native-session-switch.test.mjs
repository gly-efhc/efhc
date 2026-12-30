import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadTestModule } from "../helpers/test-compiler.mjs";

const launch = loadTestModule(new URL(
  "../../../frontend/src/lib/wallet-provider/nativeWalletSessionLaunch.ts", import.meta.url));
const OWNER = "0000000123";
const address = n => "0:" + n.toString(16).padStart(64, "0");
const observed = (slotId, n) => ({ slotId, address: address(n), chain: "-239", connected: true });
function storage() {
  const values = new Map();
  return {
    values,
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  };
}
function fixture() {
  const local = storage(), session = storage();
  let current = { globalId: OWNER, revision: "native-1" };
  const options = {
    scope: current, currentScope: () => current,
    local, session, bindings: new Set([address(1), address(2)]),
    exclusive: async (_, action) => action(),
  };
  return { options, local, session, replace: scope => { current = scope; } };
}

test("explicit Add from legacy reserves a new opaque SDK slot; old default connection untouched", async () => {
  const f = fixture();
  f.local.values.set("legacy-sdk-secret-fixture", "keep-old");
  assert.equal(await launch.requestNativeAddWallet({
    ...f.options, currentWallet: observed("legacy", 1),
  }), true);
  const next = launch.readNativeWalletLaunch(f.session);
  assert.equal(next.owner, OWNER);
  assert.equal(next.mode, "add");
  assert.equal(next.address, null);
  assert.notEqual(next.slotId, "legacy");
  const first = launch.createNativeWalletRegistry(f.options);
  assert.equal(first.list().length, 2);
  assert.equal(first.list()[0].address, address(1));
  assert.equal(f.local.values.get("legacy-sdk-secret-fixture"), "keep-old");
  const nextSdkStorage = launch.authorizeNativeWalletLaunch(next, f.options);
  assert.ok(nextSdkStorage);
  await nextSdkStorage.setItem("fixture-key", "new-secret");
  assert.equal(f.local.values.get("legacy-sdk-secret-fixture"), "keep-old");

  // Synthetic cancelled/no-wallet new session: selection of the old session
  // changes only the reload hint, with no SDK disconnect or payment.
  assert.equal(await launch.requestNativeSelectWallet({ ...f.options, address: address(1) }), true);
  const old = launch.readNativeWalletLaunch(f.session);
  assert.equal(old.slotId, "legacy");
  assert.equal(launch.authorizeNativeWalletLaunch(old, f.options), undefined);
  assert.equal(first.list().length, 2);
  assert.equal(await nextSdkStorage.getItem("fixture-key"), "new-secret");
});

test("persisted active scoped slot is restored only after exact owner and binding verification", async () => {
  const f = fixture();
  await launch.requestNativeAddWallet({ ...f.options, currentWallet: observed("legacy", 1) });
  const pending = launch.readNativeWalletLaunch(f.session);
  const oldStore = launch.authorizeNativeWalletLaunch(pending, f.options);
  await oldStore.setItem("fixture-key", "session-2");
  const registry = launch.createNativeWalletRegistry(f.options);
  await registry.recordVerified(observed(pending.slotId, 2));
  assert.equal(await launch.requestNativeSelectWallet({ ...f.options, address: address(2) }), true);
  const selected = launch.readNativeWalletLaunch(f.session);
  assert.equal(selected.mode, "active");
  assert.equal(selected.address, address(2));
  const restoredStore = launch.authorizeNativeWalletLaunch(selected, f.options);
  assert.equal(await restoredStore.getItem("fixture-key"), "session-2");
  // No inferred payer, unknown address or mismatched registry slot.
  assert.equal(launch.authorizeNativeWalletLaunch({ ...selected, address: address(1) }, f.options), null);
  assert.equal(launch.authorizeNativeWalletLaunch({
    ...selected, slotId: "00000000-0000-4000-8000-000000000099",
  }, f.options), null);
  f.options.bindings.delete(address(2));
  assert.equal(launch.authorizeNativeWalletLaunch(selected, f.options), null);
  f.replace({ globalId: "0000000124", revision: "native-2" });
  assert.equal(launch.authorizeNativeWalletLaunch(selected, f.options), null);
});

test("unavailable or foreign scope cannot create a reload request from guessed metadata", async () => {
  const f = fixture();
  assert.equal(await launch.requestNativeAddWallet({
    ...f.options, currentWallet: observed("legacy", 9),
  }), false);
  assert.equal(launch.readNativeWalletLaunch(f.session), null);
  assert.equal(await launch.requestNativeSelectWallet({ ...f.options, address: address(1) }), false);
  assert.equal(launch.readNativeWalletLaunch(f.session), null);
  f.replace({ globalId: OWNER, revision: "native-2" });
  assert.equal(await launch.requestNativeAddWallet({
    ...f.options, currentWallet: observed("legacy", 1),
  }), false);
  assert.equal(launch.readNativeWalletLaunch(f.session), null);
});

test("actual provider bootstrap injects one official connector only after verified native scope", () => {
  const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
  const provider = read("../../../frontend/src/lib/wallet-provider/WalletProvider.tsx");
  const bridge = read("../../../frontend/src/lib/wallet-provider/NativeWalletBootstrapBridge.tsx");
  const app = read("../../../frontend/src/pages/_app.tsx");
  assert.match(provider, /const hydrated = clientHydrated && request !== undefined/);
  assert.match(provider, /<WalletProviderRuntime runtime=\{tonRuntime\}>[\s\S]*?\{props\.children\}\s*\{hydrated \? \(/);
  assert.match(provider, /\{\.\.\.\(boot\?\.connector \? \{ connector: boot\.connector \} : \{ manifestUrl: props\.manifestUrl \}\)\}/);
  assert.match(bridge, /getProfileWallets<WalletsMeOut>/);
  assert.match(bridge, /authorizeNativeWalletLaunch\(request, options\)/);
  assert.match(bridge, /new TonConnect\(\{\s*manifestUrl, storage,/);
  assert.match(bridge, /getAuthAuthorizationHeader\(\) !== authorization/);
  assert.match(app, /nativeScopedWalletEnabled=\{!isBrowserShop && !isAdminRoute\}/);
  const adminBoundary = provider.slice(provider.indexOf("if (boot?.connector && dispatches === 0"), provider.indexOf("const shopScope = useRef"));
  assert.match(adminBoundary, /dispatches === 0/);
  assert.match(adminBoundary, /window.location.reload\(\)/);
  assert.doesNotMatch(adminBoundary, /disconnect\(/);
});

test("native Wallet action uses explicit reload before disconnect path and never dispatches payment", () => {
  const source = readFileSync(new URL("../../../frontend/src/components/Layout.tsx", import.meta.url), "utf8");
  const add = source.slice(source.indexOf("// The explicit native Wallet Add"), source.indexOf("if (walletSession && bindingMode && !await confirmWalletReplacement"));
  assert.match(add, /requestNativeAddWallet/);
  assert.match(add, /window.location.reload\(\)/);
  assert.match(add, /finally \{ nativeWalletNavigation.current = false; \}\s*return;/);
  assert.doesNotMatch(add, /disconnectWallet\(|sendTransaction\(/);
  const oneShot = source.slice(source.indexOf("// Explicit Add survives"), source.indexOf("function openHeaderWallet"));
  assert.match(oneShot, /mode: "pending"/);
  assert.match(oneShot, /openWalletConnect\("binding", false, true\)/);
  assert.doesNotMatch(oneShot, /sendTransaction\(/);
});
