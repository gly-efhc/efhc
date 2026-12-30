import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { loadTestModule } from "../helpers/test-compiler.mjs";

const { adoptLegacyOfficialSession, observedLegacyWallet } = loadTestModule(new URL(
  "../../../frontend/src/lib/wallet-provider/walletSessionAdoption.ts",
  import.meta.url,
));
const account = n => "0:" + n.toString(16).padStart(64, "0");
const A = { globalId: "0000000123", revision: "1" };
const B = { globalId: "0000000124", revision: "2" };
const snapshot = n => ({ account: { address: account(n), chain: "-239" } });
const row = (n, patch = {}) => ({
  wallet_address: account(n), is_active: true, proof_verified: true,
  ...patch,
});
function fixture() {
  let scope = A;
  let observed = observedLegacyWallet(snapshot(1));
  let load = async () => [row(1)];
  const values = new Map([["opaque-sdk-fixture-key", "opaque-secret-fixture"]]);
  const storage = {
    getItem(key) { return values.get(key) ?? null; },
    setItem(key, value) { values.set(key, value); },
    removeItem() { throw new Error("legacy adoption must not remove storage"); },
  };
  const deps = {
    scope: A,
    currentScope: () => scope,
    currentObservation: () => observed,
    loadBindings: () => load(),
    storage,
    exclusive: async (_, action) => action(),
  };
  return {
    deps, values,
    setScope: value => { scope = value; },
    setObserved: value => { observed = value; },
    setLoad: value => { load = value; },
  };
}

test("only official atomic mainnet wallet snapshot yields legacy observation", () => {
  assert.equal(observedLegacyWallet(snapshot(1)).address, account(1));
  assert.equal(observedLegacyWallet({ account: {
    address: account(1), chain: "-3",
  } }), null);
  assert.equal(observedLegacyWallet({ account: { address: "not-an-address", chain: "-239" } }), null);
  assert.equal(observedLegacyWallet({ address: account(1), chain: "-239" }), null);
});

test("fresh active proof-verified owner binding adopts legacy without touching SDK storage", async () => {
  const f = fixture();
  assert.equal(await adoptLegacyOfficialSession(f.deps), true);
  assert.equal(f.values.get("opaque-sdk-fixture-key"), "opaque-secret-fixture");
  assert.equal(f.values.get("efhc.tonconnect.sessions.legacy-owner"), A.globalId);
  const index = JSON.parse(f.values.get("efhc.tonconnect.sessions.index." + A.globalId));
  assert.equal(index.owner, A.globalId);
  assert.deepEqual(index.slots, [{ id: "legacy", address: account(1), selectedOrder: 1 }]);
  assert.equal(await adoptLegacyOfficialSession(f.deps), true);
  assert.equal(JSON.parse(f.values.get("efhc.tonconnect.sessions.index." + A.globalId)).order, 1);
  assert.equal([...f.values.entries()].filter(([key]) => key.startsWith("efhc."))
    .some(([, value]) => value.includes("opaque-secret-fixture")), false);
});

test("foreign/inactive/unverified or project test bindings cannot claim legacy", async () => {
  for (const bindings of [
    [row(2)], [row(1, { is_active: false })],
    [row(1, { proof_verified: false })], [row(1, { is_project_test: true })],
  ]) {
    const f = fixture();
    f.setLoad(async () => bindings);
    assert.equal(await adoptLegacyOfficialSession(f.deps), false);
    assert.equal(f.values.size, 1);
  }
});

test("pending binding lookup from replaced scope or SDK wallet does not claim storage", async () => {
  for (const replace of [
    f => f.setScope(B),
    f => f.setScope({ ...A, revision: "2" }),
    f => f.setObserved(observedLegacyWallet(snapshot(2))),
    f => f.setObserved(null),
  ]) {
    const f = fixture();
    let finish;
    f.setLoad(() => new Promise(resolve => { finish = resolve; }));
    const pending = adoptLegacyOfficialSession(f.deps);
    replace(f);
    finish([row(1)]);
    assert.equal(await pending, false);
    assert.equal(f.values.size, 1);
  }
});

test("failed binding lookup and missing exclusive lock are harmless metadata no-ops", async () => {
  const f = fixture();
  f.setLoad(async () => { throw new Error("offline"); });
  assert.equal(await adoptLegacyOfficialSession(f.deps), false);
  assert.equal(f.values.size, 1);
  const g = fixture();
  const deps = { ...g.deps, exclusive: async () => { throw new Error("unavailable"); } };
  assert.equal(await adoptLegacyOfficialSession(deps), false);
  assert.equal(g.values.size, 1);
});

test("actual app root invokes native USER adoption only, preserving independent Shop and Admin operator paths", () => {
  const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
  const app = read("../../../frontend/src/pages/_app.tsx");
  assert.match(app, /<AuthSessionProvider>[\s\S]*?<NativeWalletSessionAdoption enabled=\{!isBrowserShop && !isAdminRoute\}/);
  const bridge = read("../../../frontend/src/lib/wallet-provider/NativeWalletSessionAdoption.tsx");
  assert.match(bridge, /auth.status === "authenticated"/);
  assert.match(bridge, /!isDemoGuestSession\(\)/);
  assert.match(bridge, /getAuthSessionRevision\(\) === revision/);
  assert.match(bridge, /getAuthAuthorizationHeader\(\) === authorization/);
  assert.doesNotMatch(bridge, /\.disconnect\(|sendTransaction\(|openModal\(|new TonConnect/);
});
