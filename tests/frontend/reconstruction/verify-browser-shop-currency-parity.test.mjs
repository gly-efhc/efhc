import { fileURLToPath as sourcePathFromUrl } from 'node:url';
const sourceUrl = new URL('../../../frontend/src/reconstruction/', import.meta.url);
const sourceDir = sourcePathFromUrl(new URL('.', sourceUrl));
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
const source = readFileSync(resolve(sourceDir, "../features/browser-shop/BrowserShopPage.tsx"), "utf8");

test("package and VIP price DOM must not duplicate the payment method label", () => {
  // Each product price already renders the localized price label and method in <small>.
  // The inner <b> must contain only the numeric amount, not priceLabel() which includes the method.
  const priceRows = [...source.matchAll(/<span className="efhc-shop-product-price"><small data-shop-price-currency="true">\{t\("portal\.browser_shop\.price_label"\)\} \{methodLabel\(globalMethod\)\}<\/small><b>\{([^}]+)\}/g)];
  assert.equal(priceRows.length, 3, "one package-list and two VIP price renderers");
  for (const row of priceRows) {
    assert.doesNotMatch(row[1], /priceLabel\(/, "method label would be printed twice");
    assert.match(row[1], /priceAmountOnly\(/, "display-only amount helper required");
  }
  assert.match(source, /function priceAmountOnly\(/);
  assert.match(source, /function checkoutPriceLabel\(/, "checkout formatting must remain unchanged");
});

test("payable price is visibly larger than helper-rendered discount in both catalog views", () => {
  assert.match(source, /:global\(\.efhc-browser-shop-landing \.efhc-shop-product-price > b\)\s*\{[^}]*font-size:\s*16px/);
  assert.match(source, /:global\(\.efhc-browser-shop-landing \.efhc-shop-product-price > \.efhc-shop-reference-price > \.efhc-shop-discount\)\s*\{[^}]*font-size:\s*12px/);
  assert.match(source, /renderReferencePrice\(item, globalMethod\)/);
  assert.match(source, /data-shop-price-currency="true"\]\)\s*\{[^}]*white-space:\s*nowrap/);
  assert.match(source, /efhc-shop-reference-price"><s>\{reference\.amount\}<\/s>/);
});
