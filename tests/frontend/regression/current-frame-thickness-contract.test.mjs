import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../../../frontend/public/frame-thickness-contract.css", import.meta.url), "utf8");

test("width-only frame overrides preserve existing control boundaries and accessible focus", () => {
  assert.match(css, /prefers-contrast:\s*more/);
  assert.doesNotMatch(css, /(?:^|[;{}])\s*border\s*:/m, "Do not introduce new borders");
  assert.doesNotMatch(css, /(?:^|[;{}])\s*outline-style\s*:/m, "Do not invent focus rings");
});
