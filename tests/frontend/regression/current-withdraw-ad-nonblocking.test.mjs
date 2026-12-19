import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import test from "node:test";

const page = readFileSync(new URL("../../../frontend/src/pages/withdraw.tsx", import.meta.url), "utf8");
const adAttempt = page.match(/async function tryWithdrawAd\(\): Promise<void> \{[\s\S]*?\n  \}/)?.[0];
const withdraw = page.match(/async function createWithdraw\(\) \{[\s\S]*?\n  \}/)?.[0];
assert.ok(adAttempt);
assert.ok(withdraw);

const execute = new Function("env", `
  return async () => {
    let adOpen = false, busy = false;
    const {
      AdManager, globalId, primaryWallet, beforeSend, recordRequest,
    } = env;
    const setWithdrawAdOpen = value => { adOpen = value; };
    const setWithdrawAdBusy = value => { busy = value; };
    const setWithdrawAdPhase = () => {};
    const WITHDRAW_REQUIRED_AD_PLACEMENT_CODE = "mock-ad";
    const lang = "ru";
    const amount = "10.00000000", withdrawAmountOk = true, withdrawMinOk = true;
    const amountInputRef = { current: { value: amount } }, amountRevision = { current: 0 };
    const createWithdrawMutation = { mutateAsync: recordRequest };
    const t = value => value, toast = () => {}, confirm = () => true;
    const openWalletConnect = () => {}, format8 = value => value;
    const newIdempotencyKey = () => "mock-idempotency-key";
    const withConfirmation = async (show, valid, run) => {
      if (show() && valid({ amount, withdrawAmountOk, withdrawMinOk, primaryWallet })) {
        await run(beforeSend, () => true);
      }
    };
    ${adAttempt.replace(": Promise<void>", "")}
    ${withdraw}
    await createWithdraw();
    return { adOpen, busy };
  };
`);

async function scenario(result, allowed = true) {
  const requests = [];
  const beforeSend = () => allowed;
  const resultUi = await execute({
    AdManager: { async runRewardedAd({ onPhase, requireZeroReward }) {
      assert.equal(requireZeroReward, true);
      onPhase("loading");
      if (typeof result === "string") throw new Error(result);
      return { session: { rewarded: result } };
    }},
    globalId: "1", primaryWallet: { id: "2", wallet_address: "mock" }, beforeSend,
    async recordRequest(x) { requests.push(x); },
  })();
  assert.deepEqual(resultUi, { adOpen: false, busy: false });
  return { requests, beforeSend };
}

for (const result of ["NO_FILL", "TIMEOUT", "DAILY_LIMIT_REACHED", "USER_SKIPPED", "DISABLED", false, true]) {
  test(`confirmed withdrawal submits once after ad outcome ${result}`, async () => {
    const { requests, beforeSend } = await scenario(result);
    assert.deepEqual(requests, [{ amount: "10.00000000", walletId: "2", beforeSend, idempotencyKey: "mock-idempotency-key" }]);
  });
}

test("changed account or confirmation blocks withdrawal even after an ad failure", async () => {
  const { requests } = await scenario("NO_FILL", false);
  assert.deepEqual(requests, []);
});
