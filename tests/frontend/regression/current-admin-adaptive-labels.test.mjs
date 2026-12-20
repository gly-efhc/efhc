import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {fitAdminFontSize} from "../../../frontend/src/components/admin/fitAdminLabel.ts";

test("Admin labels keep their base font unless the slot is too narrow", () => {
  assert.equal(fitAdminFontSize(120, 100, 13), null);
  assert.equal(fitAdminFontSize(0, 100, 13), null);
  assert.equal(fitAdminFontSize(100, 0, 13), null);
  assert.equal(fitAdminFontSize(100, 100, 13), null);
  const result=fitAdminFontSize(100, 125, 13);
  assert.ok(result < 13 && result * 125 / 13 < 100);
});

test("Admin UI opts in labels only, without resizing balances or hints", () => {
  const ui=readFileSync(new URL("../../../frontend/src/components/admin/AdminDashboardUiKit.tsx",import.meta.url),"utf8");
  assert.match(ui,/efhc-admin-ui-kpi_label[^>]*ref=\{/);
  assert.match(ui,/<h1[^>]*ref=\{/);
  assert.doesNotMatch(ui,/efhc-admin-ui-kpi_(?:value|meta|hint)[^>]*ref=\{/);
});
