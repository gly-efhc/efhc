import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
const source = readFileSync(new URL("../../../frontend/src/features/browser-shop/BrowserShopPage.tsx", import.meta.url), "utf8");
test("Shop currency uses an app-owned centered chooser and static trigger, not native select", () => {
  assert.doesNotMatch(source, /<select\b|<option\b/);
  assert.match(source, /data-shop-currency-trigger="true"\s+aria-haspopup="dialog"/);
  assert.match(source, /id="shopCurrencyDialog" className="efhc-shop-wallet-modal efhc-shop-currency-modal"/);
  assert.match(source, /role="dialog" aria-modal="true" aria-labelledby="shopCurrencyTitle"/);
  assert.match(source, /\(\["TON", "USDT", "EFHC"\] as PayMethod\[\]\).map\(method/);
  assert.match(source, /aria-pressed=\{method === globalMethod\}/);
  assert.match(source, /onClick=\{\(\) => \{ chooseGlobalMethod\(method\); setCurrencyChooserOpen\(false\); \}\}/);
  assert.match(source, /\.efhc-shop-currency-select:is\(:hover,:active,:focus,:disabled\) \{ border-color: var\(--shop-line\); \}/);
});
test("currency chooser accessibility never changes payment or lock contract", () => {
  const choose = source.slice(source.indexOf("function chooseGlobalMethod"), source.indexOf("function cancelPendingWalletConnection"));
  assert.match(choose, /if \(currencySelectionLocked\) return/);
  assert.match(choose, /rememberCurrencyChoice\(method\)/);
  assert.match(choose, /rememberCheckout\(token, selectedSku, method\)/);
  assert.doesNotMatch(choose, /sendTransaction|createIntent|purchaseEfhc/);
  const modal = source.slice(source.indexOf("// Shop owns the currency chooser"),source.indexOf("if (walletChooserOpen && (!checkout"));
  assert.match(modal, /shopCheckoutBackgroundTargets\(backdrop\)/);
  assert.match(modal, /event.key === "Escape"/);
  assert.match(modal, /shopCheckoutTabbables\(dialog\)/);
  assert.match(modal, /currencyTriggerRef.current.focus/);
  assert.match(modal, /restore\(element, old\)/);
  assert.match(source, /currencyChooserOpen && !currencySelectionLocked && !orderDetailOpen && !walletChooserOpen && !walletModalOpened/);
});
