import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const contents = (path) => readFileSync(new URL(`../../../frontend/src/${path}`, import.meta.url), "utf8");
const globals = contents("styles/globals.css");

test("shared USER toasts use the ordinary ten-theme outline and retain alert kind", () => {
  assert.match(globals, /--efhc-toast-color:\s*var\(--efhc-ct-accent, var\(--tg-button\)\)/);
  assert.doesNotMatch(globals, /efhc-user-toast\[data-toast-kind="error"\][^{]*\{[^}]*--efhc-toast-color:\s*#/);
  assert.match(globals, /\.efhc-user-toast-close:focus-visible\s*\{[^}]*var\(--efhc-ct-focus,/);
  const layout = contents("components/Layout.tsx");
  assert.ok(layout.includes('item.kind === "success" ? "✓" : item.kind === "error" ? "•" : "i"'));
  assert.match(layout, /role=\{item.kind === "error" \? "alert" : "status"\}/);
});

test("visible inline notifications and empty placeholders share USER CT materials without styling arbitrary ARIA statuses", () => {
  assert.match(contents("components/ui/EmptyState.tsx"), /data-user-feedback-kind=\{props.intent \?\? "neutral"\}/);
  assert.match(contents("components/ui/telegram/TelegramInfoBlock.tsx"), /efhc-user-info-block /);
  assert.match(contents("components/ui/telegram/TelegramEmptyState.tsx"), /efhc-user-empty-block /);
  const blocks = globals.split("/* USER notification chroma:")[1].split("/* End USER notification chroma. */")[0];
  assert.match(blocks, /\[data-interface-app-mode="user"\]\[data-color-theme-id\]/);
  assert.doesNotMatch(blocks, /\[role="(?:alert|status)"\]\s*[{,]/);
  for (const marker of [
    "data-user-feedback-kind", 'data-history-state="read-error"', "efhc-history-bank-source-warning",
    "efhc-user-info-block", "efhc-user-empty-block", "efhc-network-status",
    "efhc-tonconnect-phase", "efhc-tonconnect-transaction", "efhc-direct-deposit_status",
    "efhc-withdraw-ad-status-icon", "efhc-withdraw-inline-alert",
  ]) assert.ok(blocks.includes(marker), `Missing USER notice ${marker}`);
});

test("deposit retains all ten USER palettes and withdrawal does not mount an ad portal", () => {
  const palette = contents("styles/referrals-social-brand-contract.css");
  for (let n = 1; n <= 10; n++) {
    const id = `CT-${String(n).padStart(2, "0")}`;
    const selector = `:is(.efhc-independent-shell,.efhc-user-direct-deposit-portal,.efhc-withdraw-ad-overlay)[data-interface-app-mode="user"][data-color-theme-id="${id}"]`;
    assert.match(palette.split(selector)[1]?.split("}")[0] ?? "", /--efhc-ct-accent-rgb:\d+,\d+,\d+;/, id);
  }
  assert.doesNotMatch(contents("pages/withdraw.tsx"), /surface="withdraw-ad"|AdManager|withdrawAd/);
  assert.match(contents("components/DepositModal.tsx"), /portalColorThemeId=\{colorThemeId\}/);
  assert.match(contents("components/ui/Modal.tsx"), /data-color-theme-id=\{props.portalColorThemeId\}/);
});

test("all USER toasts retain bottom placement and a uniform theme border", () => {
  const rule = globals.split(".efhc-user-toast {")[1].split("}")[0];
  assert.match(rule, /border: 1px solid var\(--efhc-ct-border,/);
  assert.match(rule, /box-shadow: none/);
  assert.match(rule, /filter: none/);
  assert.doesNotMatch(rule, /border-left/);
  assert.ok(globals.includes("bottom: calc(var(--efhc-safe-bottom) + 5.9rem)"));
  assert.match(contents("pages/panels.tsx"), /toast\(t\("[^"]+"\), "success"\)/);
});

test("cycle 0061 shared inline feedback has transparent theme material and no competing empty state", () => {
  const rule = globals.split("/* Cycle 0061: common inline feedback material")[1];
  assert.ok(rule);
  for (const marker of ["data-user-feedback-kind", "efhc-user-info-block", "efhc-user-empty-block", "efhc-game-notice", "efhc-network-status", "efhc-tonconnect-phase", "efhc-tonconnect-transaction", "efhc-direct-deposit_status", "efhc-withdraw-inline-alert", "efhc-pwa-readonly-card"])
    assert.ok(rule.includes(marker), marker);
  assert.match(rule, /background: transparent !important/);
  assert.ok(rule.includes("var(--efhc-ct-accent, var(--tg-button))"));
  assert.match(rule, /border: 1px solid var\(--efhc-ct-border,/);
  assert.ok(contents("pages/tasks.tsx").includes("!visibleCatalog.length && hasError ? null"));
  assert.ok(contents("components/referrals/ReferralListPage.tsx").includes("!listQ.isFetching && !listQ.isError"));
  assert.ok(contents("pages/panels/portfolio.tsx").includes('intent={err ? "error" : "neutral"}'));
});

test("cycle 0061 previously hidden feedback shares the USER notice contract", () => {
  assert.ok(contents("components/profile/AvatarPreferenceEditor.tsx").includes('data-user-feedback-kind={message ? "neutral" : undefined}'));
  assert.ok(contents("features/profile/AccountProviders.tsx").includes('data-user-feedback-kind="error"'));
  assert.ok(contents("components/profile/ProfileSettingsDialog.tsx").includes('data-user-feedback-kind={clearOutcome === "cleared" ? "neutral" : "error"}'));
  assert.ok(contents("components/ui/telegram/TelegramEmptyState.tsx").includes('data-user-feedback-kind={props.intent ?? "neutral"}'));
  assert.match(contents("features/shop/ShopEntryPage.tsx"), /<TelegramEmptyState\s+intent="error"/);
  // OWNER 0061/08.9 supersedes the former deposit-only notice contract.
  const deposit = contents("components/DepositModal.tsx");
  assert.doesNotMatch(deposit, /efhc-tonconnect-transaction|efhc-tonconnect-dismiss|noticeKey|showNotice/);
  assert.match(deposit, /portalColorThemeId=\{colorThemeId\}/);
  assert.doesNotMatch(deposit, /<TelegramEmptyState\s+intent="error"/);
  for (const marker of ["efhc-public-panels-preview_empty", "efhc-panels-dashboard-runtime__empty", "efhc-tasks-dashboard-runtime__empty"]) assert.ok(globals.split("/* Cycle 0061: common inline feedback material")[1].includes(marker));
  assert.match(globals, /\.efhc-user-empty-block\s*\{\s*background: transparent !important;/);
});

test("notification message text is white independently of the palette", () => {
  const textRule = contents("styles/notification-text.css");
  assert.match(textRule, /\.efhc-user-toast-message/);
  assert.match(textRule, /color:\s*#fff\s*!important/);
});
