import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { runInNewContext } from "node:vm";
import test from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const { paymentNotice } = sourceRuntime().load("features/browser-shop/paymentNotice");
const ru = JSON.parse(readFileSync(new URL("../../../frontend/public/locale/ru.json", import.meta.url)));
const created = Date.parse("2026-12-19T09:30:00Z");
function notice(minutes, flow = {}, status = "PENDING", signed = false) {
  return paymentNotice({
    purpose: "shop_external", status, created_at: new Date(created).toISOString(),
    expires_at: new Date(created + 15 * 60_000).toISOString(),
    flow_truth: { lifecycle_terminal: false, ...flow },
  }, created + minutes * 60_000, signed);
}

test("Only final cancellation offers a new request, failed orders direct to status", () => {
  const cancel = { message_key: "payment.flow.canceled", lifecycle_terminal: true };
  assert.equal(notice(1, cancel), null);
  assert.equal(notice(1, { ...cancel, lifecycle_terminal: false }, "CANCELED"), null);
  assert.equal(ru[notice(1, cancel, "CANCELED")], "Оплата отменена. Создайте новую заявку.");
  assert.equal(notice(1, cancel, "CANCELED", true), null);
  const failed = { message_key: "payment.flow.failed", lifecycle_terminal: true };
  assert.equal(ru[notice(2, failed)], "Не удалось завершить оплату. Проверьте статус заказа.");
  assert.equal(notice(2, failed, "CONFIRMED"), null);
});

test("Sent at minute 14, reloaded at minute 20 before the watcher finds the transfer", () => {
  const open = { product_state: "active", message_key: "payment.flow.active" };
  const waiting = "portal.browser_shop.intent_not_order";
  assert.equal(notice(14, open), null);
  assert.equal(notice(14, open, "PENDING", true), waiting);
  // After reload the browser has neither a signature flag nor a watcher hash.
  assert.equal(notice(15, open), waiting);
  assert.equal(notice(20, open), waiting);
  assert.equal(notice(46, open), waiting);
  const seen = { watcher_tx_hash: "test-tx" };
  assert.equal(notice(21, seen), "payment.flow.network_processing");
  assert.equal(notice(45, seen), "payment.flow.network_processing");
  assert.equal(notice(45, seen, "CONFIRMED"), null);
  assert.equal(ru[notice(45, seen, "EXPIRED")], "Срок оплаты истёк.");
  assert.equal(notice(45, { product_state: "expired", lifecycle_terminal: true }), "payment.flow.expired");
});

test("Manual review keeps its status and only the watcher retry path promises another check", () => {
  const retry = { message_key: "payment.flow.retrying", product_state: "pending_external",
    watcher_status: "error_network_retry", watcher_tx_hash: "test-tx" };
  assert.equal(ru[notice(20, retry)], "Платёж найден. Проверка продолжится автоматически.");
  assert.equal(notice(20, { ...retry, watcher_status: "error_retry" }), retry.message_key);
  for (const change of [{ watcher_status: "received" }, { watcher_tx_hash: null },
    { lifecycle_terminal: true }, { message_key: "payment.flow.network_processing" }]) {
    assert.notEqual(notice(20, { ...retry, ...change }), retry.message_key);
  }
  assert.equal(notice(45, retry), retry.message_key);
  assert.equal(ru[notice(50, { product_state: "manual_review" })], "На проверке");
  assert.equal(ru["payment.flow.manual_review"], undefined);
});

function page(path) {
  return readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");
}

test("Skipping an ad closes the modal silently and releases busy state", async () => {
  const source = page("pages/tasks.tsx");
  const fn = source.slice(source.indexOf("const watchAd ="), source.indexOf("const adPhaseLabel"));
  const noop = () => {};
  const calls = [];
  await runInNewContext(stripTypeScriptTypes(fn + '\nwatchAd({ code: "ad" });'), {
    globalId: "test", customization: {}, lang: "ru",
    setAdTaskCode: noop, setAdPhase: noop, hapticMedium: noop,
    setBusyCode: value => calls.push(value), setAdOpen: value => calls.push(value),
    ctx: { settings: {}, toast: assert.fail }, setMessage: value => assert.equal(value, null),
    AdManager: { runRewardedAd: async () => { throw new Error("USER_SKIPPED"); } },
    adManagerErrorCode: error => error.message,
  });
  assert.deepEqual(calls, [true, "ad", false, null]);
  assert.match(source, /actionLabel=\{t\("common.refresh"\)\} onAction=\{refresh\}/);
  assert.match(source, /<EmptyState title=\{t\("tasks.empty_title"\)\}/);
});

test("Store copy never bypasses the handoff owner guard or initiates a payment", async () => {
  const source = page("features/browser-shop/BrowserShopPage.tsx");
  const fn = source.slice(source.indexOf("async function executePayment"), source.indexOf("async function payCheckout"));
  const noop = () => {};
  for (const enabled of [true, false]) {
    const errors = [];
    const context = {
      token: "fixture", setSelectedSku: noop, rememberCheckout: noop, setLocalNotice: noop,
      setWalletTxPhase: noop, setEfhcVipPurchased: noop, setConfirmedOrderId: noop,
      setLocalError: value => errors.push(value), t: key => ru[key], itemType: item => item.kind,
      auth: { authenticated: true, globalId: "1" }, bootstrap: { global_id: "2" },
      SHOP_PREPAYMENT_ENABLED: enabled, getAuthAuthorizationHeader: () => "fixture",
      scopedShopOwner: "1", walletSyncRequired: false, linkedWalletChoices: [{}],
      prepayment: { run: assert.fail }, purchaseEfhc: { mutateAsync: assert.fail },
    };
    const pay = runInNewContext(stripTypeScriptTypes(fn + "\nexecutePayment"), context);
    await pay({ item: { kind: "NFT_VIP" }, method: "EFHC" });
    assert.deepEqual(errors, [""]);
    await pay({ item: { kind: "EFHC_PACKAGE" }, method: "EFHC" });
    assert.equal(errors.at(-1), "За EFHC можно купить только EFHC VIP NFT. Пакеты EFHCm доступна оплата в GRAM или USDT.");
    context.walletSyncRequired = true;
    await pay({ item: { kind: "NFT_VIP" }, method: "TON" });
    assert.equal(errors.at(-1), "Для оплаты привяжите GRAM кошелёк");
  }
});

test("Only the confirmed cancellation response closes checkout with the new request notice", async () => {
  const source = page("features/browser-shop/BrowserShopPage.tsx");
  const fn = source.slice(source.indexOf("async function cancelPreparedCheckout"), source.indexOf("const busy = createIntent"));
  for (const state of ["canceled", "prepared", "issued", "unknown"]) {
    const calls = [];
    await runInNewContext(stripTypeScriptTypes(fn + "\ncancelPreparedCheckout()"), {
      SHOP_PREPAYMENT_ENABLED: true, checkout: {}, prepared: true,
      prepaymentPending: false, prepaymentFenced: false, prepareSelection: () => ({}),
      prepayment: { run: async () => ({ state }) }, t: key => key,
      setCheckout: value => calls.push(value), setLocalNotice: key => calls.push(key),
      setLocalError: key => calls.push(key),
    });
    assert.deepEqual(calls, state === "canceled" ? [null, "payment.flow.canceled"] : ["portal.browser_shop.active_intent_error"]);
  }
});
