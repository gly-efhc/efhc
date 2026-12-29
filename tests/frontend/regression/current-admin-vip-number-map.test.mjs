import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import { runInNewContext } from "node:vm";
import { test } from "node:test";

const page = readFileSync(new URL("../../../frontend/src/pages/admin/shop.tsx", import.meta.url), "utf8");

test("The map changes only listed editable numbers, uses the shared status write and blocks duplicates", async () => {
  const entry = { number: "0001", state: "available" };
  const item = { id: "1", code: "EFHC_VIP_NFT_ANY_NUMBER_0001", status: "live" };
  const calls = [];
  let release;
  const context = {
    selectedGlobalId: "", catalogReady: true, vipProduct: {}, occupiedVipNumbers: new Set(),
    editableVipMapRows: new Map([["0001", item]]), saving: false, loading: false,
    vipMapWriteInFlight: { current: false },
    isOwnedVipNumberItem: row => ["sold", "owned", "issued", "occupied"].includes(row.status),
    statusOf: row => row.status, catalogCode: row => row.code,
    loadCatalog: async () => true,
    saveCatalogActivity: async (code, active) => {
      calls.push([code, active]);
      await new Promise(resolve => { release = resolve; });
      item.status = active ? "live" : "hidden";
      return true;
    },
  };
  const source = page.split("  function editableVipMapItem(")[1].split("  const vipNumberMap =")[0];
  const { toggleVipMapNumber } = runInNewContext(
    compileTestSnippet("function editableVipMapItem(" + source) + "\n({ toggleVipMapNumber });", context
  );
  const first = toggleVipMapNumber(entry);
  await toggleVipMapNumber(entry);
  assert.deepEqual(calls, [[item.code, false]]);
  release();
  await first;
  const second = toggleVipMapNumber({ ...entry, state: "unavailable" });
  release();
  await second;
  assert.deepEqual(calls, [[item.code, false], [item.code, true]]);
  for (const state of ["occupied", "not-listed"]) await toggleVipMapNumber({ ...entry, state });
  context.occupiedVipNumbers.add(entry.number);
  await toggleVipMapNumber(entry);
  context.occupiedVipNumbers.clear();
  context.editableVipMapRows.set(entry.number, null);
  await toggleVipMapNumber(entry);
  context.editableVipMapRows.set(entry.number, item);
  context.selectedGlobalId = "0000016003";
  await toggleVipMapNumber(entry);
  assert.equal(calls.length, 2);
  assert.match(page, /await loadCatalog\("live"\)/);
  assert.doesNotMatch(page, /saveVipNumberLists|setVipInventory|parseVipNumbers/);
  assert.match(page, /onClick=\{\(\) => void toggleVipMapNumber\(entry\)\}/);
});


test("OWNER VIP map keeps compact ten columns and three equal export controls", () => {
  const css = readFileSync(new URL("../../../frontend/src/styles/globals.css", import.meta.url), "utf8");
  assert.match(page, /\? "Карта доступности VIP NFT"/);
  assert.match(page, /requestedShopView === "vip-input" \|\| requestedShopView === "vip-map" \? "vip-map" : "products"/);
  assert.match(page, /grid grid-cols-2 gap-2" role="navigation" aria-label="Подстраницы Магазина"/);
  assert.doesNotMatch(page, /openShopView\("vip-input"\)|Управление номерами VIP NFT|data-admin-shop-vip-input-page/);
  assert.doesNotMatch(page, /Магазин · Карта номеров VIP NFT/);
  assert.match(page, /efhc-admin-vip-number-map_exports[\s\S]*?\["json", "csv", "xlsx"\][\s\S]*?\{format\.toUpperCase\(\)\}/);
  assert.match(css, /\.efhc-admin-vip-number-map_exports\{[^}]*grid-template-columns:repeat\(3,minmax\(0,1fr\)\)/);
  assert.match(css, /@media\(max-width:600px\)\{\.efhc-admin-vip-number-map_summary\{grid-template-columns:repeat\(4,minmax\(0,1fr\)\)\}[^\n]*\.efhc-admin-vip-number-map_grid\{grid-template-columns:repeat\(10,minmax\(0,1fr\)\)/);
  assert.doesNotMatch(css, /\.efhc-admin-vip-number-map_grid\{grid-template-columns:repeat\(5,/);
});
