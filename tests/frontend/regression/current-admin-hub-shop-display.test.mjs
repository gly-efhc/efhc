import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";

test("Admin Shop display uses only the trusted readonly public destination", () => {
  const page = readFileSync(new URL("../../../frontend/src/features/admin/AdminHubPage.tsx", import.meta.url), "utf8");
  const start = page.indexOf("const FIXED_HUB_TITLES");
  const end = page.indexOf("const fixedHubOrder", start);
  assert.ok(start >= 0 && end > start);
  const { hubDisplayTitle, hubDisplayUrl, isShopHub } = runInNewContext(
    compileTestSnippet(page.slice(start, end)) + "\n({ hubDisplayTitle, hubDisplayUrl, isShopHub });", { URL },
  );
  const raw = { code: "efhc_buy", title: "Магазин", url: "/hub/efhc-handoff", target_kind: "backend_handoff" };
  for (const url of ["https://pages.example/efhc/shop/", "https://release.example/base/shop/"]) {
    const item = { ...raw, canonical_url: url };
    assert.equal(hubDisplayTitle(item), "Shop");
    assert.equal(hubDisplayUrl(item), url);
    assert.equal(isShopHub(item), true);
    assert.equal(item.url, "/hub/efhc-handoff");
  }
  for (const invalid of [null, undefined, "/hub/efhc-handoff", "https://example.invalid/shop/#token=bad", "https://example.invalid/shop/?token=bad", "https://user:password@example.invalid/shop/"]) {
    assert.equal(hubDisplayUrl({ ...raw, canonical_url: invalid }), "");
  }
  const custom = { code: "hub_other", title: "Other", url: "https://example.invalid/other" };
  assert.equal(hubDisplayUrl(custom), custom.url);
  assert.equal(hubDisplayTitle(custom), custom.title);
  assert.equal(isShopHub(custom), false);
  assert.match(page, /setForm\(\{ title: hubDisplayTitle\(item\), url: hubDisplayUrl\(item\) \}\)/);
  assert.match(page, /<small>\{hubDisplayUrl\(item\) \|\| "Адрес не настроен"\}<\/small>/);
  assert.match(page, /Редактор: \$\{hubDisplayTitle\(selected\)\}/);
  assert.match(page, /readOnly=\{selectedShop\} value=\{form.url\}/);
  assert.match(page, /if \(!formReady \|\| selectedShop\) return/);
  assert.match(page, /\{!selectedShop \? <Button onClick=\{\(\) => \{ void submit\(\); \}\}/);
});
