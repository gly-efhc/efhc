import { loadTestModule } from "../helpers/test-compiler.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
const { rankProfileName } = loadTestModule(new URL("../../../frontend/src/lib/rankProfileName.ts", import.meta.url));

const source = path => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");

test("ranking views display the saved profile name exactly and preserve privacy fallback", () => {
  const hidden = "Пользователь";
  for (const name of ["EFHC Official", "Ім'я", "Иван", "@chosen", "Name_123"]) {
    assert.equal(rankProfileName(name, hidden), name);
  }
  for (const absent of [null, undefined, ""]) {
    assert.equal(rankProfileName(absent, hidden), hidden);
  }
  const page = source("pages/ranks.tsx");
  assert.match(page, /return rankProfileName\(item\.username, hiddenLabel\)/);
  assert.match(page, /const leaderboard = focusMode \? focusedContext : rankRows/);
  assert.match(page, /leaderboard\.map\([\s\S]*?<RankRow/);
  assert.match(page, /<span>\{displayName\(props\.item, props\.hiddenLabel\)\}<\/span>/);
  assert.match(source("components/RanksTable.tsx"), /rankProfileName\(item\.username, t\("ranks\.user_hidden_fallback"\)\)/);
  assert.match(source("components/dashboard/RanksDashboardRuntime.tsx"), /return rankProfileName\(item\.username, fallback\)/);
});
