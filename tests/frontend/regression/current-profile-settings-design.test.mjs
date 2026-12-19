import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const dialog = read("../../../frontend/src/components/profile/ProfileSettingsDialog.tsx");
const modal = read("../../../frontend/src/components/ui/Modal.tsx");
const reset = read("../../../frontend/src/lib/fullPwaReset.ts");

test("settings keeps only the cache clear button visible without a heading or technical paragraphs", () => {
  assert.match(dialog, /<div[^>]*data-profile-settings-maintenance/);
  assert.doesNotMatch(dialog, /<details\b|<summary\b/);
  assert.doesNotMatch(dialog, /checkApplication/);
  assert.match(dialog, /onClick=\{\(\) => void clearPublicCache\(\)\}/);
  assert.doesNotMatch(dialog, /registration\.update\(\)/);
  assert.match(dialog, /await resetEfHcApplication\(queryClient\)/);
  assert.doesNotMatch(dialog, /EFHC_PWA_(?:EMERGENCY_CLEAR_CACHE|CLEAR_PUBLIC_CACHE)/);
  assert.match(reset, /type:"EFHC_PWA_FULL_RESET"/);
  assert.match(reset, /if \(result\.status !== "reset-ready"\) throw Error/);
  assert.match(reset, /await clearDownloadedDisplaySnapshots\(queryClient\)/);
  assert.match(reset, /registration\.unregister\(\)/);
  assert.match(reset, /location\.replace\(scope\.href\)/);
  assert.doesNotMatch(dialog, /localStorage|sessionStorage|caches\.delete/);
});

test("settings portal centers and uses the same CT accent token at every setting", () => {
  assert.match(dialog, /\[data-modal-reference-layout="settings"\]\s*\{[^}]*align-items:\s*center/);
  assert.match(dialog, /\.standalone-setting-toggle\[data-active="true"\][^}]*var\(--efhc-ct-accent-rgb\)/);
  assert.match(dialog, /portalColorThemeId=\{colorThemeId\}/);
  assert.match(dialog, /aria-pressed=\{active\}/);
});

test("Settings keeps an accessible close icon without the source-row title plate", () => {
  assert.match(modal, /props\.referenceLayout === "settings"\s*\? "efhc-settings-header"/);
  assert.match(dialog, /\.efhc-settings-header\s*\{[^}]*border:\s*0;[^}]*background:\s*transparent/);
  assert.match(modal, /props\.referenceLayout === "deposit" \? "efhc-modal-header source-row" : "efhc-modal-header"/);
  assert.match(modal, /aria-label=\{[^}]+\}[\s\S]*?>\s*×\s*<\/button>/);
  assert.match(dialog, /\.efhc-reference-settings-dialog \.efhc-modal-close\s*\{[^}]*width:\s*var\(--efhc-settings-close-size\)/);
});

test("only the Settings close control has a circular 2.3 rem footprint", () => {
  assert.match(dialog, /\[data-modal-reference-layout="settings"\]\s*\.efhc-reference-settings-dialog \.efhc-modal-close\s*\{[^}]*width:\s*var\(--efhc-settings-close-size\);[^}]*height:\s*var\(--efhc-settings-close-size\);[^}]*border-radius:\s*50%/);
});



test("background music defaults on without overriding saved settings", () => {
  const settings = readFileSync(new URL("../../../frontend/src/lib/settings.ts", import.meta.url), "utf8");
  assert.match(settings, /DEFAULT_SETTINGS: UserSettings = \{[\s\S]*?music_enabled: true,/);
  assert.match(settings, /\.\.\.DEFAULT_SETTINGS,\s*\.\.\.source,/);
});

test("Back and adjacent Profile actions use one color-theme material", () => {
  const css = readFileSync(new URL("../../../frontend/src/styles/profile-themes.css", import.meta.url), "utf8");
  assert.match(css, /\[data-color-theme-id\]\s*#profilePage > \.efhc-profile-topbar :is\(button\[data-app-navigation="back"\], \.efhc-profile-topbar_actions > button\)\s*\{[^}]*color:var\(--efhc-color-text[^}]*background-color:rgba\(var\(--efhc-ct-accent-rgb\),\.055\)/);
});
