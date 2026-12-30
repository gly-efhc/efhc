import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { compileTestSource, runTestCommonJs } from "../helpers/test-compiler.mjs";

const root = fileURLToPath(new URL("../../../frontend/", import.meta.url));
const helper = resolve(root, "src/lib/wallet-provider/tonConnectRestoreGate.ts");

test("a delayed official restore with an existing HTTP session never authorizes reconnect", async () => {
  assert.ok(existsSync(helper), "wallet restore must distinguish a retained SDK session from no session");
  const { canSettleTonConnectRestore } = runTestCommonJs(compileTestSource(readFileSync(helper, "utf8")), {});
  let connected = false;
  let probes = 0;
  const sdk = { isConnected: () => connected, getSessionId: async () => { probes++; return "synthetic-session"; } };
  assert.equal(await canSettleTonConnectRestore(sdk), false);
  connected = true;
  assert.equal(await canSettleTonConnectRestore(sdk), true);
  assert.equal(probes, 1);
});

test("definite absent SDK session allows explicit connection, an exception does not", async () => {
  assert.ok(existsSync(helper));
  const { canSettleTonConnectRestore } = runTestCommonJs(compileTestSource(readFileSync(helper, "utf8")), {});
  assert.equal(await canSettleTonConnectRestore({ isConnected: () => false, getSessionId: async () => null }), true);
  assert.equal(await canSettleTonConnectRestore({ isConnected: () => false, getSessionId: async () => { throw Error("temporary"); } }), false);
  let connected = false;
  assert.equal(await canSettleTonConnectRestore({ isConnected: () => connected, getSessionId: async () => { connected = true; return null; } }), true);
});

test("the shared provider probes only the official SDK, keeps recovery and never restarts a connection", () => {
  const provider = readFileSync(resolve(root, "src/lib/wallet-provider/WalletProvider.tsx"), "utf8");
  assert.match(provider, /canSettleTonConnectRestore\(/);
  assert.match(provider, /tonConnectUI\.connector\.getSessionId\(\)/);
  assert.doesNotMatch(provider, /restoreSettled = restored \|\| restoreFailed/);
  assert.match(provider, /!target\?\.getSnapshot\(\)\.available \|\| !target\.getSnapshot\(\)\.restoreSettled/);
  assert.match(provider, /const approvedWallet = tonConnectUI\.connector\.wallet/);
  assert.match(provider, /tonConnectUI\.connector\.wallet !== approvedWallet/);
});

test("an actual provider restore effect waits through an SDK timeout and resumes without replacing the connection", async () => {
  const provider = readFileSync(resolve(root, "src/lib/wallet-provider/WalletProvider.tsx"), "utf8");
  const start = provider.indexOf("  useEffect(() => {\n    let active = true;\n    let initialFinished");
  const end = provider.indexOf("  }, [tonConnectUI]);", start) + "  }, [tonConnectUI]);".length;
  assert.ok(start >= 0 && end > start, "shared restore effect is present");
  const { canSettleTonConnectRestore } = runTestCommonJs(compileTestSource(readFileSync(helper, "utf8")), {});
  const states = [], events = new Map(), timers = new Map(); let listener, cleanup, nextTimer = 0, unsubscribed = false;
  const sdk = {
    connected: false,
    connectionRestored: Promise.resolve(false),
    connector: { getSessionId: async () => "retained-synthetic-session" },
    onStatusChange: callback => { listener = callback; return () => { unsubscribed = true; }; },
  };
  const window = {
    setTimeout: callback => { const id = ++nextTimer; timers.set(id, callback); return id; },
    clearTimeout: id => timers.delete(id),
    addEventListener: (name, callback) => events.set(name, callback),
    removeEventListener: name => events.delete(name),
  };
  const document = { visibilityState: "visible", addEventListener: window.addEventListener, removeEventListener: window.removeEventListener };
  const useEffect = callback => { cleanup = callback(); };
  const compiled = compileTestSource(provider.slice(start, end), { format: "script" });
  new Function("useEffect", "tonConnectUI", "window", "document", "setRestoreSettled", "canSettleTonConnectRestore", "console", compiled)(
    useEffect, sdk, window, document, value => states.push(value), canSettleTonConnectRestore, { info() {} },
  );
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(states, [false], "a retained pending session stays in restoration");
  assert.equal(timers.size, 1);
  sdk.connected = true;
  listener({ account: {} });
  assert.deepEqual(states, [false, true]);
  assert.equal(timers.size, 0);
  cleanup();
  assert.equal(unsubscribed, true);
  assert.equal(events.size, 0);
});

test("an account login challenge cannot disconnect a replacement wallet arriving during the request", async () => {
  const provider = readFileSync(resolve(root, "src/lib/wallet-provider/WalletProvider.tsx"), "utf8");
  const start = provider.indexOf("  const beginTonAccountLogin = useCallback(");
  const end = provider.indexOf("  const beginAdminPayoutConnection =", start);
  assert.ok(start >= 0 && end > start);
  const code = compileTestSource(provider.slice(start, end), { format: "script" });
  const first = {}, replacement = {};
  let resolveChallenge, disconnected = 0, opened = 0;
  const sdk = {
    connected: true, connector: { wallet: first },
    disconnect: async () => { disconnected++; sdk.connected = false; sdk.connector.wallet = null; },
    setConnectionNetwork() {}, setConnectRequestParameters() {},
    openModal: async () => { opened++; },
  };
  const begin = new Function("useCallback", "tonConnectUI", "restoreSettled",
    "requestTonAccountLoginChallenge", "setActiveAdapterId", "storeAdapter",
    "GENESIS_WALLET_CHAIN", "WalletAdapterUnavailableError", "assertScopedAuthority", code + "\nreturn beginTonAccountLogin;")(
    callback => callback, sdk, true, () => new Promise(resolve => { resolveChallenge = resolve; }),
    () => {}, () => {}, "-239", Error, () => {}, // unscoped legacy login
  );
  const request = begin(() => true);
  sdk.connector.wallet = replacement;
  resolveChallenge({ payload: "fixture" });
  await assert.rejects(request, /AUTH_SESSION_REPLACED/);
  assert.equal(disconnected, 0);
  assert.equal(opened, 0);
  assert.equal(sdk.connector.wallet, replacement);
});

test("a completed SDK wait cannot expose a false disconnected or stale React wallet snapshot", async () => {
  const { isTonConnectRestoreSnapshotReady } = runTestCommonJs(compileTestSource(readFileSync(helper, "utf8")), {});
  assert.equal(isTonConnectRestoreSnapshotReady(false, true, "a", "a"), false);
  assert.equal(isTonConnectRestoreSnapshotReady(true, true, "a", null), false);
  assert.equal(isTonConnectRestoreSnapshotReady(true, true, "a", "b"), false);
  assert.equal(isTonConnectRestoreSnapshotReady(true, true, "a", "a"), true);
  assert.equal(isTonConnectRestoreSnapshotReady(true, false, null, "a"), false);
  assert.equal(isTonConnectRestoreSnapshotReady(true, false, null, null), true);
  const provider = readFileSync(resolve(root, "src/lib/wallet-provider/WalletProvider.tsx"), "utf8");
  assert.match(provider, /const restoreSettled = isTonConnectRestoreSnapshotReady\(/);
});

test("scoped financial guard rejects an unknown owner or restored address instead of guessing", () => {
  const provider = readFileSync(resolve(root, "src/lib/wallet-provider/WalletProvider.tsx"), "utf8");
  const start = provider.indexOf("  const assertScopedAuthority = useCallback(");
  const end = provider.indexOf("  const [adapterRevision", start);
  assert.ok(start >= 0 && end > start);
  const code = compileTestSource(provider.slice(start, end), { format: "script" });
  const make = ({ scoped = true, current = true, enabled = true, marker = {owner:"g",slotId:"s",mode:"active",address:"A"}, address = "A", kind = "native", shopRevision = "revision" } = {}) =>
    new Function("useCallback", "scopedBoot", "scopedEnabled", "tonConnectUI", "readNativeWalletLaunch", "scopedContext",
      "window", "WalletAdapterUnavailableError", code + "\nreturn assertScopedAuthority;")(
      callback => callback, scoped ? {kind,connector:{},launch:{owner:"g",slotId:"s"},stillCurrent:()=>current} : null,
      enabled, {connector:{account:{address}}}, () => marker, {shopRevision}, {sessionStorage:{}}, Error);
  assert.doesNotThrow(() => make({scoped:false,marker:null})(true), "legacy operator path unchanged");
  assert.throws(() => make({current:false})(true));
  assert.throws(() => make({enabled:false})(true));
  assert.throws(() => make({marker:null})(true));
  assert.throws(() => make({address:"B"})(true));
  assert.throws(() => make({kind:"shop"})(true), "signed Shop marker revision is required");
  assert.doesNotThrow(() => make({kind:"shop", marker:{owner:"g",slotId:"s",mode:"active",address:"A",shopRevision:"revision"}})(true));
  assert.doesNotThrow(() => make()(true));
});
