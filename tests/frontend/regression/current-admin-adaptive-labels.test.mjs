import { loadTestModule } from "../helpers/test-compiler.mjs";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
const {fitAdminFontSize} = loadTestModule(new URL("../../../frontend/src/components/admin/fitAdminLabel.ts", import.meta.url));

test("Admin labels keep their base font unless the slot is too narrow", () => {
  assert.equal(fitAdminFontSize(120, 100, 13), null);
  assert.equal(fitAdminFontSize(0, 100, 13), null);
  assert.equal(fitAdminFontSize(100, 0, 13), null);
  assert.equal(fitAdminFontSize(100, 100, 13), null);
  const result=fitAdminFontSize(100, 125, 13);
  assert.ok(result < 13 && result * 125 / 13 < 100);
});

test("Admin dashboard opts in headings and captions, without resizing explanatory hints", () => {
  const ui=readFileSync(new URL("../../../frontend/src/components/admin/AdminDashboardUiKit.tsx",import.meta.url),"utf8");
  assert.match(ui,/efhc-admin-ui-kpi_label[^>]*ref=\{/);
  assert.match(ui,/<h1[^>]*ref=\{/);
  assert.doesNotMatch(ui,/efhc-admin-ui-kpi_(?:meta|hint)[^>]*ref=\{/);
});

test("Admin home itself opts in its title, action row and full metric value", () => {
  const page = readFileSync(new URL("../../../frontend/src/components/admin/AdminPage.tsx", import.meta.url), "utf8");
  const stat = readFileSync(new URL("../../../frontend/src/components/admin/AdminStatCard.tsx", import.meta.url), "utf8");
  assert.match(page, /<h1[^>]+ref=\{fitAdminLabel\}/);
  assert.match(page, /className="efhc-admin-actions"[^>]+data-admin-responsive-actions/);
  assert.match(stat, /ref=\{typeof props\.value === "string" \? fitAdminLabel : undefined\}[^>]*>\s*\{props\.value\}/);
});

test("Q1188 mobile role baseline is scoped to Admin content only", () => {
  const css=readFileSync(new URL("../../../frontend/src/styles/localized-label-fit.css",import.meta.url),"utf8");
  const scope=css.slice(css.indexOf("/* OWNER Q1188: compact mobile typography"));
  assert.match(scope,/@media \(max-width: 480px\)/);
  for(const block of scope.split("}").filter(x=>x.includes("font-size:"))) {
    assert.match(block,/\[data-interface-app-mode="admin"\] :is\(\.efhc-admin-shell,\.efhc-admin-dashboard-shell\)/);
  }
  assert.match(scope,/--efhc-admin-compact-title: clamp\(/);
  assert.match(scope,/--efhc-admin-compact-metric: clamp\(/);
  assert.match(scope,/min-block-size: 40px;/);
  assert.doesNotMatch(scope,/grid-template|overflow:\s*hidden|text-overflow/);
});

test("Admin inline font fitting and nowrap stop at the compact breakpoint", () => {
  const source = readFileSync(new URL("../../../frontend/src/components/admin/fitAdminLabel.ts", import.meta.url), "utf8");
  assert.match(source, /const MOBILE = "\(max-width: 480px\)"/);
  assert.match(source, /label\.restore\(\);\s*if \(compact\)/);
  assert.ok(source.indexOf("if (!compact)") < source.indexOf("document.createRange()"));
});
