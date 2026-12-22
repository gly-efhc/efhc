import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../../../frontend/public/react-runtime-layout.css", import.meta.url), "utf8");
const start = css.indexOf("/* OWNER: Profile page only;");
assert.ok(start >= 0);
const contract = css.slice(start).split("/* Profile: make the Back label")[0];

test("OWNER: exact 10 CSS px spacing is confined to Profile first-level windows", () => {
  assert.match(contract, /#profilePage\s*\{\s*--efhc-user-primary-window-gap: 10px;/);
  assert.match(contract, /row-gap: var\(--efhc-user-primary-window-gap\);/);
  assert.match(contract, /#profilePage > \[data-profile-content="profile"\]/);
  const selectors = contract.replace(/\/\*[\s\S]*?\*\//g, "").matchAll(/([^{}]+)\{[^{}]*\}/g);
  for (const [, selector] of selectors) {
    for (const line of selector.trim().split(/,\s*\n(?=\.efhc-independent-shell)/)) {
      assert.match(line, /#efhc-main-content > #profilePage/);
    }
  }
  assert.doesNotMatch(contract, /\.efhc-game-page|\.efhc-energy-page|\.efhc-faq-shell|\.efhc-ads-trust-shell|\.efhc-legal-page|\.efhc-exchange-shell|\.efhc-hub-page|\.efhc-account-providers|data-profile-content="(?:providers|wallet|history)"/);
  assert.doesNotMatch(contract, /(?:^|[;{]\s*)(?:gap|column-gap|padding(?:-block)?|height|font-size)\s*:/m);
  assert.doesNotMatch(contract, /\.space-y-|\.efhc-task-card|\.efhc-panel-tile|data-interface-app-mode="admin"/);
});
