import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const read = path => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");
const { hasConfirmedReadData, showReadLoading, showUnconfirmedReadLoading } =
  sourceRuntime().load("lib/readLoadingPresentation");

test("confirmed cached display and active loading indicator coexist until the read settles", () => {
  const pending = {data: undefined, dataUpdatedAt: 0, isPlaceholderData: false, isFetching: true};
  assert.equal(showReadLoading(pending), true, "first read still uses loading");
  assert.equal(showUnconfirmedReadLoading({...pending, data: []}), true, "unconfirmed data is not a cache hit");
  assert.equal(showUnconfirmedReadLoading({...pending, data: [], dataUpdatedAt: 42, isPlaceholderData: true}), true);
  assert.equal(showUnconfirmedReadLoading({...pending, data: null, dataUpdatedAt: 42}), true);
  for (const data of [[], {pages:[{items: []}]}, {pages:[{items: [{id:"1"}]}]}]) {
    const restored = {...pending, data, dataUpdatedAt: 42};
    assert.equal(hasConfirmedReadData(restored), true);
    assert.equal(showReadLoading(restored), true, "cached refresh still shows the active indicator");
    assert.equal(showUnconfirmedReadLoading(restored), false, "confirmed empty or populated display is not suppressed");
    assert.equal(showUnconfirmedReadLoading(pending), true, "unconfirmed display cannot become a false empty result");
    assert.equal(showReadLoading({...restored, isFetchingNextPage:true}), true, "next page still shows loading");
    assert.equal(showReadLoading({...restored, isFetching:false}), false);
  }
});

test("only owner read surfaces adopt presentation policy; request and pagination gates stay active", () => {
  const tasks=read("pages/tasks.tsx");
  assert.match(tasks,/const showLoading = loading && \(!hasConfirmedReadData\(catalogQuery\) \|\|/);
  assert.match(tasks,/Boolean\(globalId\) && !hasConfirmedReadData\(myTasksQuery\)/);
  assert.match(tasks,/{loading \? <LoadingIndicator/);
  assert.match(tasks,/{showLoading && !visibleCatalog\.length \? null/);
  const ranks=read("pages/ranks.tsx");
  assert.match(ranks,/showReadLoading\(rankQ\)/);
  assert.match(ranks,/{paging \? <LoadingIndicator/);
  assert.match(ranks,/disabled=\{rankQ\.isFetching \|\| refreshing/);
  const panels=read("pages/panels/portfolio.tsx");
  assert.match(panels,/const loading = listQuery\.isFetching;/);
  assert.match(panels,/const showLoading = showReadLoading\(listQuery\)/);
  assert.match(panels,/inFlight: inFlightPageTriggerRef\.current !== null,\s*loading,/);
  assert.match(panels,/{showLoading && items\.length > 0 \?/);
  assert.match(panels,/items\.length === 0 && !showUnconfirmedReadLoading\(listQuery\)/);
  assert.match(read("pages/withdraw.tsx"),/const loading = showReadLoading\(withdrawalsQ\)/);
  assert.match(read("pages/withdraw.tsx"),/!showUnconfirmedReadLoading\(withdrawalsQ\) && !historyError/);
  const referrals=read("components/referrals/ReferralRoster.tsx");
  assert.match(referrals,/const loading = showReadLoading\(listQ\)/);
  assert.match(referrals,/items\.length === 0 && !showUnconfirmedReadLoading\(listQ\) && !listQ\.isError/);
  assert.match(referrals,/disabled=\{listQ\.isFetching\}/);
});
