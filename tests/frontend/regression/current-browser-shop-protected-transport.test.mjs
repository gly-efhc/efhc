import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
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
  const { exchangeBrowserShopSession, selectBrowserShopPrimaryWallet, createBrowserShopIntent } = runInNewContext(
    compileTestSnippet(source.replace(/^import[\s\S]*?from "[^"]+";\s*/gm, "").replace(/^export /gm, "")) +
    "\n({ exchangeBrowserShopSession, selectBrowserShopPrimaryWallet, createBrowserShopIntent });", context,
  );
  const first = exchangeBrowserShopSession("one-time-grant");
  const second = exchangeBrowserShopSession("one-time-grant");
  assert.equal(first, second);
  assert.equal((await first).global_id, "0000000001");
  await selectBrowserShopPrimaryWallet("scoped", "1");
  await createBrowserShopIntent({ token: "scoped", sku: "EFHC_PACKAGE_10", quantity: 1, pay_method: "TON", client_nonce: "checkout-1" });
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
});
