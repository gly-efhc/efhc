import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
const load = (path) => fs.readFileSync(new URL("../../../frontend/src/" + path,import.meta.url),"utf8");
const page = load("features/browser-shop/BrowserShopPage.tsx");
const hook = load("features/browser-shop/useShopPrepayment.ts");
const service = load("services/browserShopPrepayment.service.ts");

test("feature gate keeps existing Pay available and prepayment reuses signed owner contract", () => {
  assert.match(page,/process.env.NEXT_PUBLIC_EFHC_SHOP_PREPAYMENT === "1"/);
  assert.match(page,/issue\?\.payment \?\? await createIntent\.mutateAsync/);
  assert.match(page,/: await purchaseEfhc\.mutateAsync/);
  assert.match(service,/headers: \{ "X-EFHC-Handoff": token \}/);
  assert.match(service,/action === "status" \? \{ key \} : \{\s*key, \.\.\.selection, \.\.\.\(action === "pay"/);
});
test("fence is persisted before transport and reconnect never pays in new lane", () => {
  assert.ok(hook.indexOf("write(ownerSlot.key,JSON.stringify") < hook.indexOf("await callShopPrepayment(action,token"));
  assert.match(hook,/if \(marker\.finalAction && action !== "status"\) return null/);
  assert.match(page,/if \(scope\.execute && scope\.selection && Date\.now\(\) < scope\.expiresAt && !SHOP_PREPAYMENT_ENABLED\) \{[\s\S]*?performExternalPayment\(scope\.selection, address, scope\.deliveryWalletAddress\);[\s\S]*?else \{\s*setPayerChoice\(\{ owner: scope\.owner, address \}\);\s*setCheckout\(scope\.selection\);\s*\}/);
  assert.match(page,/if \(SHOP_PREPAYMENT_ENABLED && !issue\?\.payment\) \{/);
  assert.match(service,/String\(payment\.order_id\) !== order_id/);
  assert.match(service,/String\(payment\.intent_id\) !== intent_id/);
  assert.match(page,/String\(parsed\.global_id\) !== scopedShopOwner/);
});
test("Cancel is separate from presentation and unknown state is status-only", () => {
  assert.equal((page.match(/prepayment\.run\("cancel"/g)||[]).length,1);
  assert.match(page,/!checkout \|\| !prepared \|\| prepaymentPending \|\| prepaymentFenced\) return/);
  assert.match(page,/\(!prepared \|\| prepaymentFenced\) && !prepaymentFinished/);
  const dismiss = page.split("function cancelPendingWalletConnection(")[1].split("function openCheckout(")[0];
  assert.match(dismiss,/clearWalletScope\(scope\)/);
  assert.match(page,/function clearWalletScope[\s\S]*?pendingWalletScope\.current = null/);
  assert.doesNotMatch(dismiss,/prepayment\.run|createIntent|purchaseEfhc|abortBrowserShopIntent|sendTransaction/);
  assert.match(page,/onMouseDown=\{\(event\) => \{ if \(event.target === event.currentTarget && !busy\) cancelPendingWalletConnection\(false\)/);
});

test("only matching authoritative review controls rendered amount and final Pay", () => {
  assert.match(page,/useShopPrepayment\(SHOP_PREPAYMENT_ENABLED, scopedShopOwner, token, Boolean\(checkout\), checkout \? prepareSelection\(checkout\) : null\)/);
  assert.match(page,/authoritativeAmountLabel \?\? checkoutPriceLabel\(checkout\)/);
  assert.match(hook,/scope === marker.scope/);
  assert.match(hook,/state.review\?\.review_id !== review.review_id/);
  assert.match(service,/!matchesExternalShopReview\(reviewed, payment\)/);
  assert.match(service,/action === "pay" \? \{ review_id: reviewed\?\.review_id \}/);
});


test("known wallet non-dispatch or explicit RPC refusal restores exactly the issued unpaid Shop intent", () => {
  const run = page.split("async function performExternalPayment(")[1].split("async function refreshPaymentRecovery")[0];
  assert.ok(run.indexOf("resolveSenderJettonWallet(") < run.indexOf('prepayment.run("pay"'));
  assert.match(run, /WalletUserRejectedError[\s\S]*?explicitRpcRejection/);
  assert.match(run, /issuedIntentId && \(knownNonDispatch \|\| explicitRefusal\)/);
  assert.match(run, /await abortBrowserShopIntent[\s\S]*?prepayment.run\("status"\)[\s\S]*?setActiveIntentId\(null\)/);
  assert.match(run, /else if \(walletDispatchStarted\)/);
});
