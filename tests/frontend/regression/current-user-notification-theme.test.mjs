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
  assert.doesNotMatch(blocks, /\[role="(?:alert|status)"\]\s*[{,]/);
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

test("USER toasts retain bottom placement and panel success feedback", () => {
  assert.ok(globals.includes("bottom: calc(var(--efhc-safe-bottom) + 5.9rem)"));
  assert.match(contents("pages/panels.tsx"), /toast\(t\("[^"]+"\), "success"\)/);
});

test("shared inline feedback does not compete with empty states", () => {
  assert.ok(contents("pages/tasks.tsx").includes("!visibleCatalog.length && hasError ? null"));
  const roster = contents("components/referrals/ReferralRoster.tsx");
  assert.match(roster, /const loading = showReadLoading\(listQ\);/);
  assert.match(roster, /items\.length === 0 && !showUnconfirmedReadLoading\(listQ\) && !listQ\.isError/);
  assert.ok(contents("pages/panels/portfolio.tsx").includes('intent={err ? "error" : "neutral"}'));
});

test("cycle 0061 previously hidden feedback shares the USER notice contract", () => {
  assert.ok(contents("components/profile/AvatarPreferenceEditor.tsx").includes('data-user-feedback-kind={message ? "error" : undefined}'));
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

test("withdraw history cancellation and page-load errors use the quiet five-percent CT feedback material", () => {
  const withdraw = contents("pages/withdraw.tsx");
  for (const message of ["historyError", "cancelError", "loadMoreError"]) {
    assert.match(withdraw, new RegExp('className="text-sm efhc-withdraw-inline-alert"[^>]*?role="alert"[^>]*?>\\s*\\{' + message + '\\}'));
  }
  const block = globals.split("/* OWNER: actual framed USER feedback and modal surfaces only.")[1].split("/* These are actual game dialogs")[0];
  const firstSelector = block.split("{")[1].split(",\n")[0];
  assert.match(firstSelector, /\.efhc-withdraw-inline-alert/);
  assert.match(block, /background-color:color-mix\(in srgb,#000000 95%,var\(--efhc-ct-accent\) 5%\)!important/);
  assert.match(block, /border:1px solid var\(--efhc-ct-border,/);
  assert.match(globals, /\.efhc-withdraw-shell\[data-wd\]\s+#efhc-withdraw-amount-helper\s*\{[^}]*--efhc-inline-feedback-surface:/);
  assert.doesNotMatch(globals, /:is\(\.efhc-withdraw-inline-alert,#efhc-withdraw-amount-helper\)\s*\{[^}]*--efhc-inline-feedback-surface:/);
  assert.match(contents("styles/notification-text.css"), /\.efhc-withdraw-inline-alert[\s\S]*?color:\s*#fff\s*!important/);
});

test("explicit hidden profile error feedback reaches the same quiet material in USER shell and CT portals", () => {
  const block = globals.split("/* OWNER: actual framed USER feedback and modal surfaces only.")[1].split("/* These are actual game dialogs")[0];
  const firstSelector = block.split("{")[1].split(",\n")[0];
  assert.match(firstSelector, /\[data-interface-app-mode="user"\]\[data-color-theme-id\]\s+:is\(\[data-user-feedback-kind="error"\],/);
  assert.match(block, /\[data-modal-portal="body"\]\[data-interface-app-mode="user"\]\[data-color-theme-id\]\s+\[data-user-feedback-kind="error"\]\s*\{/);
  assert.doesNotMatch(block.split("@layer efhc-user-palette-shades {")[1], /\[role=|\[data-user-feedback-kind="neutral"\]|data-field-feedback/);
  const avatar = contents("components/profile/AvatarPreferenceEditor.tsx");
  const errorKeys = [...avatar.matchAll(/setMessage\(t\("([^"]+)"\)\)/g)].map(match => match[1]);
  assert.deepEqual(errorKeys, ["profile.avatar_url_invalid", "profile.avatar_url_unavailable", "profile.avatar_save_failed", "profile.avatar_url_unavailable"]);
  assert.match(avatar, /data-user-feedback-kind=\{message \? "error" : undefined\}/);
  for (const [path, marker] of [
    ["components/profile/ProfileUsernameEditor.tsx", /data-user-feedback-kind=\{error \|\| profile\.isError \? "error"/],
    ["components/profile/ProfileSettingsDialog.tsx", /<small role="status" data-user-feedback-kind="error"/],
    ["features/profile/AccountProviders.tsx", /<p role="status" data-user-feedback-kind="error"/],
    ["features/profile/WebProfilePage.tsx", /<small role="status" data-user-feedback-kind="error"/],
  ]) assert.match(contents(path), marker);
});
