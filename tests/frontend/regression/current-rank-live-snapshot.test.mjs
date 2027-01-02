import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const page = readFileSync(new URL("../../../frontend/src/pages/ranks.tsx", import.meta.url), "utf8");
const queries = readFileSync(new URL("../../../frontend/src/queries/useRanks.ts", import.meta.url), "utf8");

test("ranks recover stale generation cursors without mixing pages or reranking scores", () => {
  assert.match(page, /page\.snapshot_at === rankQ\.data\?\.snapshot_at/);
  assert.match(page, /page\.snapshot_at !== contextSnapshot/);
  assert.match(page, /const stalePage = Boolean\(rankQ\.data/);
  assert.match(page, /if \(!focusMode && manualPaging && stalePage && !moreQ\.isFetching\)/);
  assert.match(page, /void refresh\(false\)/);
  assert.match(page, /setManualPaging\(false\)/);
  assert.match(page, /sort\(\(a, b\) => a\.rank_pos - b\.rank_pos\)/);
  assert.match(queries, /discardRankTopSnapshot\(queryClient, globalId\)/);
  assert.doesNotMatch(queries, /refetchInterval/);
});
