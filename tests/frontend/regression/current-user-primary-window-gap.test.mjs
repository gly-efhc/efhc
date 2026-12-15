import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const css = readFileSync(new URL("../../../frontend/public/react-runtime-layout.css", import.meta.url), "utf8");
const contract = css.slice(css.indexOf("/* OWNER: one vertical rhythm for first-level USER Game windows."));

test("OWNER: first-level USER window rhythm has one screenshot-calibrated vertical token", () => {
  assert.match(contract, /--efhc-user-primary-window-gap: 8\.5px;/);
  assert.match(contract, /row-gap: var\(--efhc-user-primary-window-gap\);/);
  assert.match(contract, /#efhc-main-content > :is\(/);
  assert.match(contract, /#profilePage > \[data-profile-content="profile"\]/);
  assert.match(contract, /\.efhc-exchange-shell > \.efhc-exchange-body-variant/);
  assert.match(contract, /\.efhc-hub-page > \.efhc-hub-choice-grid/);
  assert.doesNotMatch(contract, /(?:^|[;{]\s*)(?:gap|column-gap|padding(?:-block)?|height|font-size)\s*:/m);
  assert.doesNotMatch(contract, /\.space-y-|\.efhc-task-card|\.efhc-panel-tile|data-interface-app-mode="admin"/);
});
