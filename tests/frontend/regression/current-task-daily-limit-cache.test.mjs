import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

test("Ad daily-limit cache survives restart, isolates Global ID and resets on UTC date", () => {
  const disk = new Map();
  const h = sourceRuntime({storage:disk});
  const c = h.load("lib/ads/dailyLimitCache.ts");
  const owner = "0000000088", second = "0000000077";
  const day = Date.parse("2026-11-10T23:59:59Z");
  c.writeAdDailyLimits(owner, new Set(["AD_A", "AD_B"]), day);
  assert.deepEqual([...c.readAdDailyLimits(owner,day)],["AD_A","AD_B"]);
  assert.deepEqual([...c.readAdDailyLimits(second,day)],[]);
  assert.deepEqual([...c.readAdDailyLimits(owner,day+1000)],[]);
  const reloaded = sourceRuntime({storage:disk}).load("lib/ads/dailyLimitCache.ts");
  assert.deepEqual([...reloaded.readAdDailyLimits(owner,day)],["AD_A","AD_B"]);
});
test("Fresh same-day quota increase clears only the corresponding cached denial", () => {
  const disk = new Map();
  const { readAdDailyLimits, writeAdDailyLimits, reconcileAdDailyLimits } =
    sourceRuntime({storage:disk}).load("lib/ads/dailyLimitCache.ts");
  const owner = "0000000088", second = "0000000077";
  const day = Date.parse("2026-11-10T12:00:00Z");
  // A legacy denial from the previous client has no stored limit.
  writeAdDailyLimits(owner, new Set(["LEGACY", "AD_A", "AD_B", "AD_C"]), day, { AD_A: 20, AD_B: 10, AD_C: 10 });
  writeAdDailyLimits(second, new Set(["AD_A"]), day, { AD_A: 20 });
  assert.equal(reconcileAdDailyLimits(owner, [{ code: "AD_A", limit: 20, remaining: 1 }], day), null);
  assert.equal(reconcileAdDailyLimits(owner, [{ code: "AD_B", limit: 100, remaining: 0 }], day), null);
  assert.deepEqual([...reconcileAdDailyLimits(owner, [
    { code: "AD_A", limit: 100, remaining: 80 },
    { code: "LEGACY", limit: 100, remaining: 80 },
    { code: "AD_B", limit: 10, remaining: 1 },
    { code: "AD_C", limit: 15, remaining: 5 },
  ], day)], ["AD_B"]);
  assert.deepEqual([...readAdDailyLimits(owner, day)], ["AD_B"]);
  assert.deepEqual([...readAdDailyLimits(second, day)], ["AD_A"]);
});
test("Tasks only persist display limits, never replay reward requests offline",()=>{
  const tasks=readFileSync(fileURLToPath(new URL("../../../frontend/src/pages/tasks.tsx",import.meta.url)),"utf8");
  assert.match(tasks,/DAILY_LIMIT_REACHED/);
  assert.match(tasks,/writeAdDailyLimits\(globalId, next\)/);
  assert.match(tasks,/readAdDailyLimits\(globalId\)/);
  assert.match(tasks,/!myTasksQuery.isFetchedAfterMount[\s\S]*?!myTasksQuery.isSuccess \|\| myTasksQuery.isFetching/);
  assert.match(tasks,/reconcileAdDailyLimits\(globalId, freshProgress\)/);
  const cache=readFileSync(fileURLToPath(new URL("../../../frontend/src/lib/ads/dailyLimitCache.ts",import.meta.url)),"utf8");
  assert.doesNotMatch(cache,/reward_efhcb|bonus_balance|private_key|wallet_seed/);
});
