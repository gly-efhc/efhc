import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const read = path => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");
const selector = 'html[data-admin-active-color-theme-id] .efhc-modal-overlay[data-modal-portal="body"]:has([data-withdraw-decision-modal],[data-admin-vip-decision-modal])';
function assertDecisionBackdrop() {
  const css = read("styles/admin-primitives.css");
  const rule = css.split(selector + " {")[1]?.split("}")[0];
  assert.ok(rule, "only the two existing request-decision portals should blur");
  assert.deepEqual(rule.trim().split("\n").map(line => line.trim()), [
    "-webkit-backdrop-filter:blur(8px);",
    "backdrop-filter:blur(8px);",
  ]);
}
test("Admin withdrawal request decision blurs its background only", () => {
  const source = read("pages/admin/withdrawals.tsx");
  assert.match(source, /<Modal\s+surface="admin-withdraw-decision"[\s\S]*?data-withdraw-decision-modal="[^"]+"/);
  assertDecisionBackdrop();
});
test("Admin VIP NFT request decision blurs its background only", () => {
  const source = read("components/admin/AdminVipNftRequestsPanel.tsx");
  assert.match(source, /<Modal\s+open=\{decisionOpen && selected !== null\}[\s\S]*?data-admin-vip-decision-modal="[^"]+"/);
  assertDecisionBackdrop();
});
