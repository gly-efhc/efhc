import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";

const source = readFileSync(new URL("../../../frontend/src/components/admin/AdminTonInboxHumanPanel.tsx", import.meta.url), "utf8");

test("GRAM refresh accepts only 1–168 hours and never reports a failed reconciliation as completed", () => {
  const start = source.indexOf("function parseReconcileHours(");
  const end = source.indexOf("export function AdminTonInboxHumanPanel(");
  assert.ok(start >= 0 && end > start);
  const functions = runInNewContext(compileTestSnippet(source.slice(start, end)) + "\n({ parseReconcileHours, reconcileResultMessage });");
  for (const value of ["", "0", "-1", "1.5", "169", "1000", "abc"]) assert.equal(functions.parseReconcileHours(value), null);
  for (const value of ["1", "6", "168"]) assert.equal(functions.parseReconcileHours(value), Number(value));
  const failed = functions.reconcileResultMessage({ ok: false, processed: 0, credited: 0, errors: 1 }, 6);
  assert.equal(failed.ok, false);
  assert.match(failed.text, /Обновление не завершено/);
  assert.match(failed.text, /Ошибок: 1/);
  assert.equal(functions.reconcileResultMessage({ ok: true, processed: 2, credited: 1, errors: 0 }, 6).ok, true);
  assert.equal(functions.reconcileResultMessage(null, 6).ok, false);
  assert.match(source, /if \(reconcileInFlight\.current \|\| lastHours === null\) return;/);
  assert.match(source, /setReconcileMessage\(reconcileResultMessage\(result, lastHours\)\)/);
});
