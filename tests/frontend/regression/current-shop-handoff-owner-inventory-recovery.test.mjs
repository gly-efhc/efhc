import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import test from "node:test";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";

const root = new URL("../../../frontend/src/", import.meta.url);
const page = readFileSync(new URL("features/browser-shop/BrowserShopPage.tsx", root), "utf8");
const queries = readFileSync(new URL("queries/useBrowserShop.ts", root), "utf8");
function between(source, start, end) {
  const i = source.indexOf(start), j = source.indexOf(end, i);
  assert.ok(i >= 0 && j > i, "actual Shop transition must exist");
  return source.slice(i, j);
}
const exchangeEffect = between(page,
  "  useEffect(() => {\n    if (!incomingHandoff) return;",
  "  const proofBootstrap");
async function exchange(previousOwner, nextOwner, staleGrant = false) {
  const values = {
    activeIntentId: "91", createdExpiresAt: "previous-expiry", selectedOrder: { id: "77" },
    checkout: { item: { sku: "old-sku" } }, confirmedOrderId: "77", reservedVipNumber: "0123",
    paymentRecoveryRequired: true, selectedSku: "old-sku", token: "",
    pendingWalletConnection: true, payerChoice: {owner:previousOwner,address:"old-payer"}, deliveryChoice: {owner: previousOwner,address:"old-choice"}, walletChooserOpen: true,
  };
  const stored = new Map();
  const lastScopedShopOwner = { current: previousOwner };
  const pendingHandoff = { current: staleGrant ? "another-grant" : "new-grant" };
  const signals = [];
  const context = {
    incomingHandoff: "new-grant", pendingHandoff, lastScopedShopOwner,
    deferredWalletAction: { current: {} }, pendingWalletScope: { current: {} },
    discardUnsignedShopReview: owner => signals.push({discardedOwner: owner}),
    shopRequestErrorKey: error => { throw error; },
    ORDERS_PAGE: 20,
    window: { sessionStorage: { setItem: (key, value) => stored.set(key, value) } },
    SCOPE_TOKEN_KEY: "scope", useEffect: fn => fn(),
    exchangeBrowserShopSession: async grant => {
      assert.equal(grant, "new-grant");
      return { global_id: nextOwner, token: "new-scope", expires_at: "2099-01-01T00:00:00Z" };
    },
  };
  for (const name of [
    "activeIntentId", "createdExpiresAt", "selectedOrder", "checkout", "confirmedOrderId",
    "reservedVipNumber", "selectedVipNumber", "customEfhcAmount", "selectedSku", "token",
    "incomingHandoff", "localError", "localNotice", "handoffErrorKey", "deniedPaymentCredential",
    "paymentRecoveryRequired", "efhcVipPurchased", "walletTxPhase", "pendingWalletConnection", "deliveryChoice", "walletChooserOpen",
    "walletRestoreWaiting", "ordersVisibleCount", "payerChoice",
    "vipSearch",
  ]) {
    context["set" + name[0].toUpperCase() + name.slice(1)] = value => {
      values[name] = value;
      if (name === "token") signals.push({ token: value, activeIntentId: values.activeIntentId });
    };
  }
  runInNewContext(compileTestSnippet(exchangeEffect), context);
  await new Promise(resolve => setImmediate(resolve));
  return { values, stored, signals, lastScopedShopOwner, pendingWalletScope: context.pendingWalletScope };
}
test("new verified Shop owner cannot inherit a prior owner's intent, checkout, history or recovery fence", async () => {
  const same = await exchange("0000000123", "0000000123");
  assert.equal(same.values.activeIntentId, "91");
  assert.equal(same.values.paymentRecoveryRequired, true);
  assert.equal(same.signals[0].activeIntentId, "91");
  const changed = await exchange("0000000123", "0000000124");
  assert.equal(changed.values.activeIntentId, null);
  assert.equal(changed.values.checkout, null);
  assert.equal(changed.values.selectedOrder, null);
  assert.equal(changed.values.pendingWalletConnection, false);
  assert.equal(changed.pendingWalletScope.current, null);
  assert.equal(changed.values.deliveryChoice, null);
  assert.equal(changed.values.payerChoice, null);
  assert.equal(changed.values.walletChooserOpen, false);
  assert.equal(changed.values.paymentRecoveryRequired, false);
  assert.equal(changed.values.confirmedOrderId, "");
  assert.equal(changed.values.reservedVipNumber, "");
  assert.equal(changed.lastScopedShopOwner.current, "0000000124");
  assert.deepEqual(changed.signals, [{discardedOwner:"0000000123"}, { token: "new-scope", activeIntentId: null }]);
  const stale = await exchange("0000000123", "0000000124", true);
  assert.equal(stale.values.activeIntentId, "91");
  assert.equal(stale.stored.size, 0);
  assert.equal(stale.signals.length, 0);
});

const createIntentHook = between(queries, "export function useBrowserShopCreateIntent", "function purchaseKey")
  .replace("export function", "function");
test("selected NFT reservation invalidates inventory once, without adding latency to wallet dispatch", async () => {
  const calls = [];
  let finishCatalog;
  const catalogPending = new Promise(resolve => { finishCatalog = resolve; });
  const hook = runInNewContext(compileTestSnippet(createIntentHook + "\nuseBrowserShopCreateIntent;"), {
    useQueryClient: () => ({
      invalidateQueries: ({ queryKey }) => {
        calls.push(queryKey);
        return queryKey[1] === "catalog" ? catalogPending : Promise.resolve();
      },
    }),
    useMutation: opts => opts,
    createBrowserShopIntent: () => {},
    queryKeys: { browserShop: {
      bootstrap: token => ["browser-shop", "bootstrap", token],
      profile: token => ["browser-shop", "profile", token],
      intentStatus: (token, id) => ["browser-shop", "intent-status", token, id],
      catalog: ["browser-shop", "catalog"],
    } },
  })("scope");
  try {
    await hook.onSuccess({ intent_id: "11" }, { sku: "EFHC_VIP_NFT_NUMBER_0123" });
    assert.equal(calls.filter(key => key[1] === "catalog").length, 1);
    await hook.onSuccess({ intent_id: "12" }, { sku: "EFHC_PACKAGE_10" });
    assert.equal(calls.filter(key => key[1] === "catalog").length, 1);
    await hook.onSuccess({ intent_id: "13" }, { sku: "EFHC_VIP_NFT_ANY" });
    assert.equal(calls.filter(key => key[1] === "catalog").length, 1);
  } finally { finishCatalog(); }
});
