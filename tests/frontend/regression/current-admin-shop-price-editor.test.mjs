import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

const table = readFileSync(new URL("../../../frontend/src/features/admin/AdminShopPriceTable.tsx", import.meta.url), "utf8");
const page = readFileSync(new URL("../../../frontend/src/pages/admin/shop.tsx", import.meta.url), "utf8");
const browser = readFileSync(new URL("../../../frontend/src/features/browser-shop/BrowserShopPage.tsx", import.meta.url), "utf8");

test("Price editor follows Username, updates one discount and shows real discount", () => {
  assert.match(table, /function priceEditorChanged\(/);
  const code = table.slice(table.indexOf("function decimalInput("), table.indexOf("type Editing ="));
  const { priceEditorChanged } = runInNewContext(compileTestSnippet(code) + "\n({ priceEditorChanged });");
  assert.equal(priceEditorChanged("0.35", "0.35", 2), false);
  assert.equal(priceEditorChanged("0.3", "0.30", 2), false);
  assert.equal(priceEditorChanged("0.35", "0.30", 2), true);
  assert.equal(priceEditorChanged("", "0.30", 2), true);
  assert.match(table, /document\.addEventListener\("pointerdown", dismissOutside, true\)/);
  assert.match(table, /type=\{changed \? "submit" : "button"\}/);
  assert.match(table, /aria-label=\{changed \? \(edit.currency \? "Сохранить скидку" : "Сохранить цену"\) : "Отмена"\}/);
  assert.match(table, /onDiscount\(edit.code, edit.currency, Number\(edit.value\)\)/);
  assert.match(page, /discount_percent: percent/);
  assert.doesNotMatch(table, /Пересчитать 15 цен/);
  const source = browser.slice(browser.indexOf("function referencePriceAmount("), browser.indexOf("function customRateLabel("));
  const { referencePriceAmount } = runInNewContext(compileTestSnippet(source) + "\n({ referencePriceAmount });", {
    isVipAnyItem: () => false, itemType: () => "EFHC_PACKAGE", isCustomEfhcPackage: () => false,
    fixedEfhcPackageSlot: () => true, isPublished: () => true, methodAllowed: () => true,
  });
  const item = { methods: { TON: { price: "2.90", reference_price: "3.50" } } };
  const offer = referencePriceAmount(item, "TON");
  assert.equal(offer.amount, "3.50");
  assert.equal(offer.discount, "17");
  item.methods.TON.reference_price = "17.50";
  item.methods.TON.price = "14.88";
  assert.equal(referencePriceAmount(item, "TON").discount, "15");
  item.methods.TON.price = "14.00";
  assert.equal(referencePriceAmount(item, "TON").discount, "20");
  item.methods.TON.reference_price = "3.50";
  item.methods.TON.price = "3.50";
  assert.equal(referencePriceAmount(item, "TON"), null);
  assert.match(browser, /t\("portal\.browser_shop\.price_label"\)/);
  assert.match(table, /priceCell\(vipCode, priceField, "VIP NFT, обычная " \+ currency\)/);
  assert.match(table, /priceCell\(selectedCode, priceField, "VIP NFT, привилегированная " \+ currency\)/);
  assert.doesNotMatch(table, /Рыночная|Акционная/);
  const vipContext = { isVipAnyItem: () => true, itemType: () => "NFT_VIP", isCustomEfhcPackage: () => false,
    fixedEfhcPackageSlot: () => false, isPublished: () => true, methodAllowed: () => true };
  const vipReference = runInNewContext(compileTestSnippet(source) + "\n({ referencePriceAmount });", vipContext).referencePriceAmount;
  assert.equal(vipReference({ methods: { EFHC: { price: "750.00000000", reference_price: "800.00000000" } } }, "EFHC"), null);
  assert.doesNotMatch(browser, /linkedGlobalId \? `ID /);
  assert.match(browser, /username \? " · " : ""/);
});
