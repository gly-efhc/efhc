import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import test from "node:test";

const page = readFileSync(new URL("../../../frontend/src/pages/withdraw.tsx", import.meta.url), "utf8");
const withdraw = page.match(/async function createWithdraw\(\) \{[\s\S]*?\n  \}/)?.[0];
assert.ok(withdraw);

const execute = new Function("env", `
  return async () => {
    const { globalId, primaryWallet, walletBindingReady, approved, amountOk, latestAmount, beforeSend, recordRequest, connectWallet } = env;
    const amount = "10.00000000", withdrawAmountOk = amountOk, withdrawMinOk = true;
    const amountInputRef = { current: { value: amount } }, amountRevision = { current: 0 };
    const createWithdrawMutation = { mutateAsync: recordRequest }, createAttempt = env.createAttempt;
    const t = value => value, toast = () => {}, confirm = () => approved;
    const openWalletConnect = connectWallet, format8 = value => value;
    const newIdempotencyKey = () => "mock-idempotency-key";
    const withConfirmation = async (show, valid, run) => {
      if (show() && valid({ amount: latestAmount, withdrawAmountOk, withdrawMinOk, primaryWallet })) {
        await run(beforeSend, () => true);
      }
    };
    ${withdraw}
    await createWithdraw();
  };
`);

async function scenario(overrides = {}) {
  const requests = [];
  const createAttempt = { current: null };
  let connectCount = 0;
  const beforeSend = () => !overrides.deniedBeforeSend;
  await execute({
    globalId: "1", primaryWallet: { id: "2", wallet_address: "mock" }, walletBindingReady: true,
    approved: true, amountOk: true, latestAmount: "10.00000000", beforeSend, createAttempt,
    async recordRequest(x) { requests.push(x); },
    connectWallet() { connectCount++; },
    ...overrides,
  })();
  return { requests, connectCount, beforeSend, createAttempt };
}

test("withdraw page cannot open or request advertising during withdrawal", () => {
  assert.doesNotMatch(page, /AdManager|withdrawAd|runRewardedAd|surface="withdraw-ad"|ad_required/);
});

test("confirmed withdrawal submits directly with the same wallet and idempotency guard", async () => {
  const { requests, beforeSend, createAttempt } = await scenario();
  assert.deepEqual(createAttempt.current, { owner: "1", revision: 0, walletId: "2" });
  assert.deepEqual(requests, [{ amount: "10.00000000", walletId: "2", beforeSend, idempotencyKey: "mock-idempotency-key" }]);
});

for (const [label, overrides] of [
  ["cancelled confirmation", { approved: false }],
  ["invalid amount", { amountOk: false }],
  ["changed amount", { latestAmount: "11.00000000" }],
  ["missing owner", { globalId: null }],
  ["invalidated confirmation", { deniedBeforeSend: true }],
]) {
  test(`${label} still blocks submission`, async () => {
    const result = await scenario(overrides);
    assert.deepEqual(result.requests, []);
    assert.equal(result.createAttempt.current, null);
  });
}

test("unknown wallet binding never opens a connection or submits", async () => {
  const { requests, connectCount } = await scenario({ primaryWallet: null, walletBindingReady: false });
  assert.deepEqual(requests, []);
  assert.equal(connectCount, 0);
});

test("missing primary wallet still requires connection and cannot submit", async () => {
  const { requests, connectCount } = await scenario({ primaryWallet: null });
  assert.deepEqual(requests, []);
  assert.equal(connectCount, 1);
});


test("Admin advertising no longer presents the retired withdrawal requirement", () => {
  const adminAds = readFileSync(new URL("../../../frontend/src/pages/admin/ads.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(adminAds, /Обязательная реклама при выводе|WITHDRAW_REQUIRED_AD_PLACEMENT_CODE|data-admin-ads-system-placement/);
  const systemPlacements = readFileSync(new URL("../../../frontend/src/lib/ads/systemPlacements.ts", import.meta.url), "utf8");
  assert.match(systemPlacements, /return code === WITHDRAW_REQUIRED_AD_PLACEMENT_CODE/);
});
