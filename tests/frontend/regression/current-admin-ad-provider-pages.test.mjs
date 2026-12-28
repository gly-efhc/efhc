import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
const read = path => readFileSync(new URL("../../../" + path, import.meta.url), "utf8");
const page = read("frontend/src/pages/admin/ads.tsx");
const palette = read("frontend/src/styles/admin-active-palette.css");
const registry = read("backend/app/services/ads/provider_registry.py");
test("ad metrics follow the active Admin palette and normalize zero without altering numeric values", () => {
  assert.match(page, /data-admin-ads-metric="true"[\s\S]*?border-\[color:var\(--efhc-admin-canon-border\)\]/);
  assert.match(palette, /--efhc-admin-canon-border: color-mix\(in srgb,var\(--efhc-admin-palette-accent\)/);
  assert.match(page, /grid grid-cols-2 gap-2" data-admin-ads-map/);
  assert.match(page, /\? "\$0\.00" : "\$" \+ periodRevenue/);
  assert.match(page, /\["Доход", revenueLabel, periodLabel\]/);
});
test("seven approved TON provider schemas open independently with only required masked credentials", () => {
  const admin = read("backend/app/services/admin/admin_ads_service.py");
  const approved = registry.split("TON_PROVIDER_CODES:")[1].split("def get_descriptor")[0];
  assert.deepEqual([...approved.matchAll(/"([a-z]+)"/g)].map(match => match[1]), ["adsgram","monetag","adexium","gigapub","cleanads","adloop","adsun"]);
  assert.match(admin, /codes = \(\*TON_PROVIDER_CODES, "builtin_timer"\)/);
  for (const provider of ["gigapub","cleanads","adloop","adsun"]) {
    assert.ok(registry.split("PENDING_PROVIDER_DESCRIPTORS:")[1].includes(`"${provider}": ProviderDescriptor(`));
  }
  assert.match(page, /disabled=\{\["PENDING_RUNTIME_INTEGRATION", "CABINET_CONTRACT_REQUIRED"\]\.includes\(selected\.contract_status\)\}/);
  for (const provider of ["adsgram","monetag","adexium","gigapub","cleanads","adloop","adsun"]) {
    assert.ok(registry.includes('"' + provider + '": ProviderDescriptor('));
  }
  assert.match(page, /query: \{ provider: provider\.code \}/);
  assert.match(page, /selectedCode \? "\/admin\/ads" : "\/admin"/);
  assert.match(page, /providers\.filter\(provider => provider\.code !== "builtin_timer"\)/);
  assert.match(page, /provider\.code === "builtin_timer"\)[\s\S]*?data-admin-ads-diagnostics/);
  assert.match(page, /selected && edit && edit\.providerCode === selected\.code/);
  assert.match(page, /connectionFields\.filter\(\(field\) => !field\.secret\)/);
  assert.match(page, /connectionFields\.filter\(\(field\) => field\.secret\)/);
  assert.match(page, /selected\.secret_masks\[field\.name\]/);
  assert.match(page, /type="password"/);
  assert.match(page, /neededConnectionField\(selected, field\)/);
  assert.match(page, /field\.required \|\|/);
  assert.match(page, /body: connectionSaveBody\(selected, edit\)/);
  assert.match(page, /public_config: \{ \.\.\.preservedPublic, \.\.\.edit\.publicConfig \}/);
  assert.match(page, /provider\.source === "env"/);
  assert.doesNotMatch(page, /Настройки показа|Страны, языки и дополнительные настройки|Проверить показ|Проверить запрос|Сбросить ошибку/);
  assert.match(page, /adminPath\(ADMIN_ADS_PROVIDER_PATH, \{ code: selected\.code \}\)/);
});
