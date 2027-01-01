import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import { sourceRuntime } from "../helpers/source-runtime.mjs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";

const root = new URL("../../../frontend/src/", import.meta.url);
const source = readFileSync(new URL("services/browserShop.service.ts", root), "utf8");

test("Shop scoped entry, wallet selection and intent writes carry idempotency keys without native credentials or exchange replay", async () => {
  const calls = [];
  let nextKey = 0;
  const context = {
    apiRequest: async (path, method, options) => {
      calls.push({ path, method, options });
      if (path === "/shopfront/session/exchange") return { token: "scoped", global_id: "0000000001", expires_at: "2099-01-01T00:00:00Z" };
      return {};
    },
    newIdempotencyKey: () => "key-" + (++nextKey),
    ensureBrowserShopCreateIntentRequest: body => body,
    parseBrowserShopCreateIntentResponse: body => body,
    SHOPFRONT_CREATE_INTENT_PATH: "/shopfront/create-intent",
  };
  const { exchangeBrowserShopSession, selectBrowserShopPrimaryWallet, createBrowserShopIntent, purchaseBrowserShopWithEfhc } = runInNewContext(
    compileTestSnippet(source.replace(/^import[\s\S]*?from "[^"]+";\s*/gm, "").replace(/^export /gm, "")) +
    "\n({ exchangeBrowserShopSession, selectBrowserShopPrimaryWallet, createBrowserShopIntent, purchaseBrowserShopWithEfhc });", context,
  );
  const first = exchangeBrowserShopSession("one-time-grant");
  const second = exchangeBrowserShopSession("one-time-grant");
  assert.equal(first, second);
  assert.equal((await first).global_id, "0000000001");
  await selectBrowserShopPrimaryWallet("scoped", "1");
  await createBrowserShopIntent({ token: "scoped", sku: "EFHC_PACKAGE_10", quantity: 1, pay_method: "TON", payer_wallet: "0:" + "2".repeat(64), client_nonce: "checkout-1" });
  assert.equal(calls.length, 3);
  assert.equal(calls[0].path, "/shopfront/session/exchange");
  assert.equal(calls[1].path, "/shopfront/primary-wallet");
  assert.equal(calls[2].path, "/shopfront/create-intent");
  for (const call of calls) {
    assert.equal(call.method, "POST");
    assert.equal(call.options.shopScope, true);
    assert.equal(typeof call.options.idempotencyKey, "string");
    assert.ok(call.options.idempotencyKey);
    assert.equal(call.options.headers.Authorization, undefined);
  }
  assert.equal(calls[0].options.headers["X-EFHC-Handoff"], "one-time-grant");
  assert.equal(calls[1].options.headers["X-EFHC-Handoff"], "scoped");
  assert.equal(calls[2].options.headers["X-EFHC-Handoff"], "scoped");
  assert.equal(calls[2].options.idempotencyKey, "checkout-1");
  assert.equal(calls[2].options.body.payer_wallet, "0:" + "2".repeat(64));
  const delivery="0:"+"4".repeat(64);
  await purchaseBrowserShopWithEfhc({sku:"EFHC_VIP_NFT_ANY",quantity:1,idempotencyKey:"internal-test",delivery_wallet:delivery},"scoped");
  assert.equal(calls[3].path,"/shopfront/purchase-efhc");
  assert.equal(calls[3].options.body.delivery_wallet,delivery);
  assert.equal(calls[3].options.headers["X-EFHC-Handoff"],"scoped");
  await purchaseBrowserShopWithEfhc({sku:"EFHC_VIP_NFT_ANY",quantity:1,idempotencyKey:"native-test",delivery_wallet:delivery});
  assert.equal(calls[4].path,"/shop/purchase-efhc");
  assert.equal(calls[4].options.body.delivery_wallet,undefined);
});

test("active Shop wire requires payer_wallet and preserves the server echo independently of recipient", () => {
  const {BrowserShopCreateIntentRequestSchema, BrowserShopCreateIntentResponseSchema} =
    sourceRuntime().load("lib/api/generated/economicUserSeamValidators.ts");
  const payer="0:"+"2".repeat(64), merchant="0:"+"3".repeat(64);
  const request={token:"scoped",sku:"EFHC_PACKAGE_10",quantity:1,pay_method:"TON"};
  assert.equal(BrowserShopCreateIntentRequestSchema.safeParse(request).success,false);
  assert.equal(BrowserShopCreateIntentRequestSchema.parse({...request,payer_wallet:payer}).payer_wallet,payer);
  const delivery="0:"+"4".repeat(64);
  assert.equal(BrowserShopCreateIntentRequestSchema.parse({...request,sku:"EFHC_VIP_NFT_ANY",payer_wallet:payer,delivery_wallet:delivery}).delivery_wallet,delivery);
  const response=BrowserShopCreateIntentResponseSchema.parse({
    global_id:"0000000001",intent_id:"1",order_id:"2",item_type:"EFHC_PACKAGE",pay_method:"TON",
    amount:"1.00",external_amount_atomic:"1000000000",external_decimals:9,external_amount_display:"1.00",
    memo:"fixture",to_wallet:merchant,payer_wallet:payer,delivery_wallet:delivery,expires_at:"2099-01-01T00:00:00Z",
  });
  assert.equal(response.payer_wallet,payer);
  assert.equal(response.to_wallet,merchant);
  assert.equal(response.delivery_wallet,delivery);
});


test("successful Shop submission only signals the owned intent with bounded verification retries", async () => {
  const calls = [];
  let current = true;
  let checked = 0;
  const context = {
    apiRequest: async (path, method, options) => {
      calls.push({path, method, options});
      return {intent_id: "17", state: calls.length === 2 ? "terminal" : "pending"};
    },
    newIdempotencyKey: () => "fixture-hint",
    ApiError: class extends Error {},
    setTimeout: fn => fn(),
  };
  const { notifyBrowserShopSubmitted } = runInNewContext(
    compileTestSnippet(source.replace(/^import[\s\S]*?from "[^"]+";\s*/gm, "").replace(/^export /gm, "")) +
    "\n({ notifyBrowserShopSubmitted });", context,
  );
  await notifyBrowserShopSubmitted("scoped", "17", () => current, () => { checked++; });
  assert.equal(calls.length, 2);
  assert.equal(checked, 2);
  for (const call of calls) {
    assert.equal(call.path, "/shopfront/intent-submitted");
    assert.equal(call.method, "POST");
    assert.equal(call.options.headers["X-EFHC-Handoff"], "scoped");
    assert.equal(call.options.shopScope, true);
    assert.equal(JSON.stringify(call.options.body), JSON.stringify({intent_id:"17",submitted:true}));
    assert.equal(call.options.beforeSend(), true);
  }
  current = false;
  await notifyBrowserShopSubmitted("scoped", "17", () => current, () => {});
  assert.equal(calls.length, 2);
  current = true;
  calls.length = 0;
  context.apiRequest = async (_path, _method, options) => {
    calls.push(options);
    return {intent_id:"17", state:"pending"};
  };
  await notifyBrowserShopSubmitted("scoped", "17", () => current, () => {});
  assert.equal(calls.length, 4);
});

test("Shop launches verification only after TonConnect success; journal includes pending without calling it paid", () => {
  const page = readFileSync(new URL("features/browser-shop/BrowserShopPage.tsx", root), "utf8");
  assert.match(page, /await sendTransaction\([\s\S]*?recordTonConnectReceipt\([\s\S]*?notifyBrowserShopSubmitted\(paymentScope\.token, parsed\.intent_id/);
  assert.equal((page.match(/notifyBrowserShopSubmitted\(/g) || []).length, 1);
  const predicate = page.match(/const sameSubmissionScope = \(\) => ([\s\S]*?);/)[1];
  assert.match(predicate, /owner === paymentScope\.owner/);
  assert.match(predicate, /token === paymentScope\.token/);
  assert.match(predicate, /verifiedCheckoutOwner/);
  assert.doesNotMatch(predicate, /\.tab|samePaymentScope/);
  assert.match(page, /if \(sameSubmissionScope\(\)\) \{\s*void notifyBrowserShopSubmitted/);
  assert.match(page, /order\.status === "PENDING" \|\| isPaidOrder\(order\)/);
  assert.match(page, /normalized === "PENDING"\) return tr\("portal\.browser_shop\.status_awaiting_confirmation"\)/);
  assert.match(page, /normalized === "PAID_AUTO"\) return tr\("portal\.browser_shop\.status_confirmed"\)/);
});
