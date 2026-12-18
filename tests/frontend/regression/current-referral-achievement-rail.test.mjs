import assert from "node:assert/strict";
import { test } from "node:test";
import { referralAchievementFill } from "../../../frontend/src/lib/referral-achievement-rail.ts";

test("the referral rail reaches the center of each circle at its level threshold", () => {
  for (let level = 1; level <= 5; level++) {
    const expected = 10 + 20 * (level - 1);
    assert.ok(Math.abs(referralAchievementFill(level, 0) * .9 - expected) < 1e-9);
    assert.equal(referralAchievementFill(level - 1, 1), referralAchievementFill(level, 0));
  }
});

test("the rail fills only the attained fraction before and between circles", () => {
  assert.equal(referralAchievementFill(0, 0), 0);
  assert.ok(Math.abs(referralAchievementFill(0, .5) * .9 - 5) < 1e-9);
  assert.ok(Math.abs(referralAchievementFill(2, .5) * .9 - 40) < 1e-9);
  assert.equal(referralAchievementFill(5, 1), 100);
  assert.equal(referralAchievementFill(NaN, NaN), 0);
});
