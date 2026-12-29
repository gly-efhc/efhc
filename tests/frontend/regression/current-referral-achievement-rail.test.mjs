import { loadTestModule } from "../helpers/test-compiler.mjs";
import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
const { referralAchievementFill } = loadTestModule(new URL("../../../frontend/src/lib/referral-achievement-rail.ts", import.meta.url));

test("full-width referral rail reaches each attained circle without shifting its threshold", () => {
  for (let level = 1; level < 5; level++) {
    const center = 10 + 20 * (level - 1);
    assert.equal(referralAchievementFill(level, 0), center);
    assert.equal(referralAchievementFill(level - 1, 1), center);
  }
  assert.equal(referralAchievementFill(4, 1), 90, "last milestone center");
  assert.equal(referralAchievementFill(5, 0), 100, "fill the final cap only on attaining level five");
});

test("the rail fills only the attained fraction before and between circles", () => {
  assert.equal(referralAchievementFill(0, 0), 0);
  assert.equal(referralAchievementFill(0, .5), 5);
  assert.equal(referralAchievementFill(2, .5), 40);
  assert.equal(referralAchievementFill(5, 1), 100);
  assert.equal(referralAchievementFill(NaN, NaN), 0);
});
test("milestones retain number, Lvl and threshold with full-width theme rail",()=>{
  const css=readFileSync(new URL("../../../frontend/src/styles/referral-achievement-rail.module.css",import.meta.url),"utf8");
  const page=readFileSync(new URL("../../../frontend/src/pages/referrals.tsx",import.meta.url),"utf8");
  assert.match(css,/--achievement-circle-size: 1\.35rem/);
  assert.match(css,/inset-inline: 0;/);
  assert.match(css,/background: var\(--achievement-accent\) !important/);
  assert.match(page,/data-referral-achievement-dot="true">\s*\{step\.level\}/);
  assert.match(page,/<strong><span data-i18n-fixed-token="Lvl">Lvl<\/span> \{step\.level\}<\/strong>\s*<span[^>]*data-referral-achievement-dot="true">[\s\S]*?<\/span>\s*<small>/);
  assert.match(css,/top: calc\(var\(--achievement-label-height\) \+ var\(--achievement-row-gap\) \+ var\(--achievement-circle-size\) \/ 2\)/);
  assert.match(page,/data-referrals-remaining="true">\{stats \? new Intl\.NumberFormat\(ctx\.lang\)\.format\(stats\.refs_to_next\) : "—"\}/);
});
