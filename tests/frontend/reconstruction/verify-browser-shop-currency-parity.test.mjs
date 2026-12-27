import { fileURLToPath as sourcePathFromUrl } from 'node:url';
const sourceUrl = new URL('../../../frontend/src/reconstruction/', import.meta.url);
const sourceDir = sourcePathFromUrl(new URL('.', sourceUrl));
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
const source = readFileSync(resolve(sourceDir, "../features/browser-shop/BrowserShopPage.tsx"), "utf8");

test("package and VIP payable price renders amount then currency together once", () => {
  const priceRows = [...source.matchAll(/<span className="efhc-shop-product-price"><b data-shop-price-currency="true">\{([^\n]+?)<\/b>/g)];
  assert.equal(priceRows.length, 3, "one package-list and two VIP price renderers");
  for (const row of priceRows) {
    assert.match(row[1], /\$\{priceAmountOnly\([^,]+, globalMethod\)\} \$\{methodLabel\(globalMethod\)\}/);
    assert.equal([...row[1].matchAll(/methodLabel\(/g)].length, 1);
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
