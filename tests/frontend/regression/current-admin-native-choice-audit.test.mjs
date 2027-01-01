import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const root = new URL("../../../frontend/src/", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");

test("Admin selectors retain application modal, source values and static frames", () => {
  const economy = read("pages/admin/economy.tsx");
  const dashboard = read("components/dashboard/DashboardToolbar.tsx");
  const ads = read("pages/admin/ads.tsx");
  const bonuses = read("pages/admin/bonuses.tsx");
  const date = read("components/admin/AdminDateField.tsx");
  const theme = read("styles/admin-primitives.css");
  const economyTheme = read("styles/admin-economy.module.css");
  assert.match(economy, /<Modal[^>]*surface="admin-select"/);
  assert.match(economy, /data-admin-economy-year-grid="true"/);
  assert.match(economy, /data-admin-economy-month-grid="true"/);
  assert.match(economy, /choose\(\{ year, month: start \}\)/);
  assert.match(economyTheme, /\.periodGrid \.periodSquare \{[^}]*aspect-ratio:1/);
  assert.doesNotMatch(economy, /<AdminThemedSelect|Период движения средств/);
  assert.match(dashboard, /props\.options && props\.options\.length > 0/);
  assert.match(dashboard, /<AdminThemedSelect/);
  assert.match(dashboard, /props\.onIntervalChange\?\.\(event\.target\.value\)/);
  assert.equal((ads.match(/<AdminDateField\b/g) ?? []).length, 2);
  assert.equal((bonuses.match(/<AdminDateField\b/g) ?? []).length, 2);
  assert.match(ads, /value=\{customFrom\} onChange=\{setCustomFrom\}/);
  assert.match(ads, /value=\{customTo\} onChange=\{setCustomTo\}/);
  assert.match(ads, /\$\{customFrom\}T00:00:00Z/);
  assert.match(ads, /\$\{customTo\}T23:59:59Z/);
  assert.match(bonuses, /value=\{dateFrom\} onChange=\{setDateFrom\}/);
  assert.match(bonuses, /value=\{dateTo\} onChange=\{setDateTo\}/);
  for (const source of [economy, dashboard, ads, bonuses, date]) {
    assert.doesNotMatch(source, /<select\b|type=["'](?:date|month|week|time|datetime-local)["']/);
  }
  assert.match(date, /<Modal[^>]*surface="admin-select"/);
  assert.match(date, /if \(date !== value\) onChange\(date\)/);
  assert.match(date, /onClick=\{\(\) => choose\(""\)\}/);
  assert.match(date, /ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7/);
  assert.match(date, /data-modal-initial-focus=/);
  assert.match(theme, /\.efhc-admin-date-field \{[\s\S]*?block-size:var\(--efhc-admin-ui-action-height,40px\)[\s\S]*?border:1px solid var\(--efhc-admin-canon-border\)!important/);
  assert.match(economyTheme, /\.monthSelect \{[^}]*block-size:var\(--efhc-admin-ui-action-height,40px\)[^}]*border:1px solid var\(--efhc-admin-canon-border\)!important/);
});

test("Gregorian calendar preserves exact dates including leap years, empty and boundaries", () => {
  const { parseAdminCalendarDate, adminCalendarCells, adminCalendarDateString, shiftAdminCalendarMonth } =
    sourceRuntime().load("components/admin/adminCalendar");
  assert.equal(parseAdminCalendarDate(""), null);
  assert.equal(parseAdminCalendarDate("2027-02-29"), null);
  assert.equal(parseAdminCalendarDate("1900-02-29"), null);
  assert.equal(parseAdminCalendarDate("0000-01-01"), null);
  assert.equal(parseAdminCalendarDate("2027-01-1"), null);
  assert.deepEqual(structuredClone(parseAdminCalendarDate("2000-02-29")), {year: 2000, month: 2, day: 29});
  assert.equal(adminCalendarDateString(1, 2, 3), "0001-02-03");
  assert.deepEqual(structuredClone(shiftAdminCalendarMonth({year: 2026, month: 12}, 1)), {year: 2027, month: 1});
  assert.deepEqual(structuredClone(shiftAdminCalendarMonth({year: 2027, month: 1}, -1)), {year: 2026, month: 12});
  assert.deepEqual(structuredClone(shiftAdminCalendarMonth({year: 1, month: 1}, -1)), {year: 1, month: 1});
  assert.deepEqual(structuredClone(shiftAdminCalendarMonth({year: 9999, month: 12}, 1)), {year: 9999, month: 12});
  const cells = adminCalendarCells({year: 2027, month: 1});
  assert.equal(cells.findIndex(Boolean), 4);
  assert.equal(cells.filter(Boolean).length, 31);
  assert.equal(cells.length % 7, 0);
  assert.equal(adminCalendarCells({year: 2000, month: 2}).filter(Boolean).length, 29);
});
