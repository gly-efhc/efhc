import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const root = new URL("../../../frontend/src/", import.meta.url);
const read = (path) => readFileSync(new URL(path, root), "utf8");

test("ADMIN portaled feedback has padding and canonical corners", () => {
  const palette = read("styles/admin-active-palette.css");
  const primitives = read("styles/admin-primitives.css");
  const alertRules = palette.match(/[^{}]*\.efhc-admin-task-modal-error[^{}]*\{[^{}]*\}/g) || [];
  const geometryRules = primitives.match(/[^{}]*\.efhc-admin-task-modal-error[^{}]*\{[^{}]*\}/g) || [];
  assert.ok(geometryRules.some(rule => rule.includes("padding-inline:.65rem")));
  assert.ok(geometryRules.some(rule => rule.includes("padding-block:.45rem")));
  assert.ok(geometryRules.some(rule => rule.includes("data-admin-primitive=\"modal\"")));
  assert.doesNotMatch(palette, /\[role="(?:status|alert)"\]/);
  assert.doesNotMatch(primitives, /\[role="(?:status|alert)"\]/);
  for (const path of ["AdminStorageStatusCard", "AdminRetentionPreviewPanel", "AdminDailyReportControl"]) {
    assert.match(read(`components/admin/${path}.tsx`), /role="alert" data-admin-feedback="error"/);
  }
  assert.ok(alertRules.some(rule => rule.includes("border:1px solid var(--efhc-admin-canon-border)")));
  assert.match(primitives, /\.efhc-admin-task-modal-error[^{}]*\{[^{}]*border-radius:var\(--efhc-admin-ui-control-radius,12px\)!important/);
});

test("ADMIN static field rule covers text and number inputs, not USER", () => {
  const css = read("styles/admin-primitives.css");
  const rule = css.match(/[^{}]*input\[type="number"\][^{}]*\{[^{}]*border:1px solid var\(--efhc-admin-canon-border-strong\)!important[^{}]*\}/s)?.[0];
  assert.ok(rule);
  assert.match(rule, /data-interface-app-mode="admin"/);
  assert.match(rule, /input\[type="text"\]/);
  assert.match(rule, /data-modal-portal="body"/);
  assert.match(rule, /:not\(\[data-admin-task-user-preview\] \*\)/);
  assert.match(rule, /border-radius:var\(--efhc-admin-ui-control-radius\)!important/);
  assert.doesNotMatch(rule, /input\[type="checkbox"\]/);
});

test("Tasks keeps failure and refresh without redundant error card", () => {
  const page = read("pages/admin/tasks.tsx");
  assert.doesNotMatch(page, /Не удалось загрузить задания/);
  assert.match(page, /onRefresh=\{\(\) => loadTasks\(\)\}/);
  assert.match(page, /!loadError && !loading && !tasks\.length/);
  assert.match(page, /data-admin-task-load-state=\{loadError \? "error"/);
});
