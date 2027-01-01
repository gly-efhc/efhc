import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const read = name => readFileSync(fileURLToPath(new URL("../../../"+name,import.meta.url)),"utf8");
const card = read("frontend/src/components/admin/AdminTaskManager.tsx");
const map = read("frontend/src/components/admin/AdminSystemHealthDashboardRuntime.tsx");
const storage = read("frontend/src/components/admin/AdminStorageStatusCard.tsx");

test("task manager is closed by default; only visible expanded scope can poll", () => {
  assert.match(card,/useState\(false\)/);
  assert.match(card,/if \(!expanded \|\| !visible \|\| !inView/);
  assert.match(card,/card\.current\?\.open === true/);
  assert.match(card,/visibilityState === "visible"/);
  assert.match(card,/IntersectionObserver/);
  assert.match(card,/intervalMs = 5000/);
  assert.match(card,/setTimeout\(poll, Math\.max/);
  assert.match(card,/clearTimeout\(timer\)/);
  assert.match(card,/abort\.current\?\.abort\(\)/);
  assert.doesNotMatch(card,/setInterval\(/);
  assert.doesNotMatch(card,/runtime-services|database-runtime/);
});
test("service and database observations remain outside the live task manager", () => {
  assert.match(map,/\/admin\/observability\/runtime-services/);
  assert.match(map,/VERSION EFHC SFX/);
  assert.match(storage,/\/admin\/observability\/database-runtime/);
  assert.doesNotMatch(map,/runtime-resources|setInterval\(/);
  assert.doesNotMatch(storage,/runtime-resources|setInterval\(/);
});
