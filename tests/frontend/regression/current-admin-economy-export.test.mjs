import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const root = new URL("../../../frontend/src/", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");

test("monthly economy export is explicit, scoped to selected month and uses standard native download", () => {
  const page = read("pages/admin/economy.tsx");
  const service = read("services/adminLogExport.service.ts");
  assert.match(page, /downloadNativeAdminLog\(\{\s*scope: "economy_monthly", format: "xlsx", rows: "all", month_start: selectedMonth\s*\}/);
  assert.match(page, /data-admin-economy-monthly-export="true"/);
  assert.match(page, /disabled=\{exporting \|\| !canExport\}/);
  assert.match(page, /completedDays === 0/);
  assert.doesNotMatch(page, /— нет точного подтверждения\. Остатки показаны только при зафиксированном состоянии на границе месяца\./);
  assert.match(service, /grant\?\.filename !== \x60EFHC_economy_monthly_\$\{request\.month_start\}\.xlsx\x60/);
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
