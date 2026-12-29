import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";

const root = new URL("../../../frontend/src/", import.meta.url);
const source = readFileSync(new URL("features/browser-shop/BrowserShopPage.tsx", root), "utf8");
const api = readFileSync(new URL("lib/api.ts", root), "utf8");
function between(text, begin, end) {
  const i = text.indexOf(begin);
  const j = text.indexOf(end, i);
  assert.ok(i >= 0 && j > i, "actual Shop recovery source must exist");
  return text.slice(i, j);
}
const attemptCode = between(source, "type InternalPurchaseAttempt", "function normalizedCustomEfhcWhole");
const errorCode = between(source, "function isInsufficientEfhcFunds", "function shopRequestErrorKey");
const apiClass = between(api, "export class ApiError", "function readPayloadCode").replace("export class", "class");
const catchBlock = between(source,
  "if (attempt && await recover(attempt).catch(() => false)) return;",
  "      } finally {\n        paymentFlight.current = false;");
function fixture() {
  const map = new Map();
  let keys = 0, notice = "";
  const runtime = runInNewContext(compileTestSnippet(
    apiClass + "\n" + attemptCode + "\n" + errorCode + "\n" +
    `async function reject(owner, attempt, caught, sameScope = true, recovered = false) {
      const recover = async () => recovered;
      const stillScoped = () => sameScope;
      const t = key => key;
      const setLocalNotice = notice;
      const setLocalError = notice;
      ${catchBlock}
    }
    ({ ApiError, internalPurchaseAttempt, getStoredInternalPurchaseAttempt, reject });`), {
      window: { sessionStorage: {
        getItem: key => map.get(key) ?? null,
        setItem: (key, value) => map.set(key, value),
        removeItem: key => map.delete(key),
      } },
      newIdempotencyKey: () => "key-" + (++keys),
      notice: value => { notice = value; },
    });
  return { ...runtime, getNotice: () => notice };
}
test("proven insufficient EFHC releases only the exact failed marker and permits a different VIP SKU", async () => {
  const runtime = fixture();
  const owner = "0000000123", other = "0000000124";
  const sku = "EFHC_VIP_NFT_ANY", cheaper = "EFHC_VIP_NFT_NUMBER_0123";
  const key = runtime.internalPurchaseAttempt(owner, sku);
  const otherKey = runtime.internalPurchaseAttempt(other, sku);
  const attempt = { sku, idempotencyKey: key };
  const exactError = new runtime.ApiError({
    status: 422, code: "DEMO_API_FAILED", payload: { error: "insufficient_efhc_balance" },
  });
  // An old response cannot discard another exact request or another owner.
  await runtime.reject(owner, { sku, idempotencyKey: "stale" }, exactError);
  assert.equal(runtime.getStoredInternalPurchaseAttempt(owner)?.idempotencyKey, key);
  await runtime.reject(owner, attempt, exactError, false);
  assert.equal(runtime.getStoredInternalPurchaseAttempt(owner)?.idempotencyKey, key);
  await runtime.reject(owner, attempt, exactError);
  assert.equal(runtime.getNotice(), "portal.browser_shop.insufficient_funds");
  assert.equal(runtime.getStoredInternalPurchaseAttempt(owner), null);
  assert.equal(runtime.getStoredInternalPurchaseAttempt(other)?.idempotencyKey, otherKey);
  const replacement = runtime.internalPurchaseAttempt(owner, cheaper);
  assert.ok(replacement && replacement !== key);
  // No terminal proof: retain the original attempt even if the error text looks familiar.
  await runtime.reject(owner, { sku: cheaper, idempotencyKey: replacement },
    new runtime.ApiError({ status: 500, payload: { error: "insufficient_efhc_balance" } }));
  assert.equal(runtime.getStoredInternalPurchaseAttempt(owner)?.idempotencyKey, replacement);
  await runtime.reject(owner, { sku: cheaper, idempotencyKey: replacement },
    new Error("network failure"));
  assert.equal(runtime.getStoredInternalPurchaseAttempt(owner)?.idempotencyKey, replacement);
  assert.equal(runtime.internalPurchaseAttempt(owner, sku), null);
});
