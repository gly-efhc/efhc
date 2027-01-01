import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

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
  const css = read("../../../frontend/src/styles/ordinary-actions.css");
  assert.match(css, /\[aria-pressed="true"\][^}]*var\(--efhc-ct-accent-rgb/);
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

test("country chooser stays in source but is not mounted in development settings", () => {
  assert.match(dialog, /const SHOW_COUNTRY_PICKER = false;/);
  assert.match(dialog, /SHOW_COUNTRY_PICKER && props\.open \? \(\s*<CompactCountryCarousel/);
  assert.match(dialog, /preferred_country: normalizePreferredCountry\(code\)/);
});

test("Settings uses the Profile button material and compact tab geometry", () => {
  const css = read("../../../frontend/src/styles/ordinary-actions.css");
  const tabs = read("../../../frontend/src/features/profile/profile-navigation.module.css");
  assert.equal((dialog.match(/data-efhc-ordinary-action="true"/g) || []).length, 3);
  assert.match(dialog, /grid-template-columns:\s*minmax\(0,\s*1fr\)\s*var\(--efhc-profile-tab-column\)/);
  for(const token of ["--efhc-profile-tab-height", "--efhc-profile-tab-padding", "--efhc-profile-tab-radius"]) {
    assert.ok(dialog.includes("var(" + token + ")"));
    assert.ok(css.includes(token + ":"));
  }
  assert.match(tabs, /min-height:\s*2\.15rem/);
  assert.match(tabs, /border-radius:\s*\.68rem/);
  assert.match(css, /background:\s*transparent\s*!important/);
  assert.match(css, /--efhc-ordinary-active-edge:\s*\.68/);
  assert.match(css, /data-efhc-ordinary-action[\s\S]*aria-pressed="true"/);
});

test("The legacy Balance-active tint is neutralized on that tab, not on history filters", () => {
  const tabs = read("../../../frontend/src/features/profile/profile-navigation.module.css");
  assert.match(tabs, /#profilePage\[data-profile-active-tab="history"\][^}]*\[data-profile-trust-tab="history"\][^}]*background:\s*transparent\s*!important/);
  assert.doesNotMatch(tabs, /history-filter/);
});

test("Animation is a positive toggle while persisted reduce_motion and other settings retain their meaning", () => {
  const { profileSettingActive } = sourceRuntime().load("lib/profileSettingPresentation");
  assert.equal(profileSettingActive("reduce_motion", false), true, "existing false enables animation");
  assert.equal(profileSettingActive("reduce_motion", true), false, "existing true disables animation");
  for (const key of ["sfx_enabled", "haptics_enabled", "music_enabled"]) {
    assert.equal(profileSettingActive(key, true), true);
    assert.equal(profileSettingActive(key, false), false);
  }
  assert.match(dialog, /const active = profileSettingActive\(key, props\.settings\[key\]\);/);
  assert.match(dialog, /data-active=\{active \? "true" : "false"\}/);
  assert.match(dialog, /aria-pressed=\{active\}/);
  assert.match(dialog, /onClick=\{\(\) => props\.setSettings\(\{ \.\.\.props\.settings, \[key\]: !props\.settings\[key\] \}\)\}/);
  assert.match(dialog, /t\(active \? "common.on" : "common.off"\)/);
  const store = read("../../../frontend/src/lib/settings.ts");
  assert.match(store, /reduce_motion: false,/);
  assert.match(store, /reduce_motion: source\.reduce_motion,/);
  const app = read("../../../frontend/src/pages/_app.tsx");
  assert.match(app, /if \(settings\.reduce_motion\) \{\s*document\.documentElement\.dataset\.reduceMotion = "1";/);
  const expected = {"en":"Animation","da":"Animation","nl":"Animatie","fil":"Animasyon","fr":"Animations","de":"Animationen","hi":"एनिमेशन","id":"Animasi","it":"Animazioni","ja":"アニメーション","ko":"애니메이션","ms":"Animasi","pl":"Animacja","pt":"Animação","ru":"Анимация","es":"Animación","sw":"Uhuishaji","th":"ภาพเคลื่อนไหว","tr":"Animasyon","uk":"Анімація","vi":"Hiệu ứng động"};
  for (const [lang, label] of Object.entries(expected)) {
    const dict = JSON.parse(read(`../../../frontend/public/locale/${lang}.json`));
    assert.equal(dict["profile.reduce_motion"], label, lang);
  }
  assert.equal(JSON.parse(read("../../../frontend/src/lib/portuguese-brazil.json"))["profile.reduce_motion"], "Animação");
});
