import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const root = new URL("../../../frontend/src/", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");

test("one period selector controls the whole economy and protected workbook", () => {
  const page = read("pages/admin/economy.tsx");
  const service = read("services/adminLogExport.service.ts");
  const css = read("styles/admin-economy.module.css");
  assert.match(page, /downloadNativeAdminLog\(\{\s*scope: "economy_monthly", format: "xlsx", rows: "all"/);
  assert.match(page, /selection\.month === null \? \{ year: selection\.year \} : \{ month_start: selection\.month \}/);
  assert.match(page, /data-admin-economy-monthly-export="true"/);
  assert.match(page, /disabled=\{exporting \|\| !canExport\}/);
  assert.match(page, /const YEARS = \[2026, 2027, 2028, 2029\]/);
  assert.match(page, /month-grid="true"/);
  assert.match(page, /start > today/);
  assert.match(page, /const selectedYear = selection\?\.year/);
  assert.match(page, /\?year=\$\{selectedYear\}/);
  assert.match(page, /selection !== null[\s\S]*<PeriodEconomy selection=\{selection\}/);
  assert.match(page, /const values = annual \? report\.values : month\?\.values/);
  const period = page.slice(page.indexOf("function PeriodEconomy"), page.indexOf("export default"));
  assert.doesNotMatch(period, /value: null/);
  assert.match(period, /Снимок Банка: <DateLabel value=\{stockAt\}/);
  assert.doesNotMatch(page, /<select\b|AdminThemedSelect|const PERIODS/);
  assert.match(css, /grid-template-columns:repeat\(4,minmax\(0,1fr\)\)/);
  assert.match(css, /aspect-ratio:1/);
  assert.match(service, /EFHC_economy_monthly_\$\{request\.month_start\}\.xlsx/);
  assert.match(service, /EFHC_economy_yearly_\$\{request\.year\}-01-01\.xlsx/);
  assert.match(service, /grant\?\.filename !== economyFilename/);
  assert.match(service, /runPreparedDownload/);
});

test("economy tables round only the outer frame and retain inner separators", () => {
  const css = read("styles/admin-economy.module.css");
  const table = css.match(/\.table \{([^}]+)\}/)?.[1] ?? "";
  assert.match(table, /border-collapse:separate;border-spacing:0/);
  assert.match(table, /border-radius:var\(--efhc-admin-canon-radius,12px\)/);
  assert.match(table, /table-layout:fixed/);
  const cells = css.match(/\.table :is\(th,td\) \{([^}]+)\}/)?.[1] ?? "";
  assert.match(cells, /border-bottom:1px solid/);
  assert.doesNotMatch(cells, /border-radius|overflow:hidden/);
  assert.match(css, /\.table :is\(tbody,tfoot\):last-child tr:last-child :is\(th,td\) \{border-bottom:0\}/);
});
