import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const read = p => readFileSync(new URL(
  "../../../frontend/src/" + p, import.meta.url,
), "utf8");

test("technical disclosure and Database keep the same exact row radius", () => {
  const page = read("components/admin/AdminTechnicalDiagnosticsEvidence.tsx");
  const system = read("components/admin/AdminSystemHealthDashboardRuntime.tsx");
  const css = read("styles/admin-theme03-canon.css");
  const primitives = read("styles/admin-primitives.css");
  assert.match(page, /<details className="efhc-admin-system-technical-details border/);
  assert.doesNotMatch(page, /rounded-3xl/);
  assert.match(system, /label: "База данных"/);
  assert.match(system, /className="efhc-admin-system-health-row"/);
  assert.match(primitives, /--efhc-admin-row-radius:\.78rem;/);
  const group = css.split("/* One compact-position radius:")[1].split("{");
  assert.match(group[0], /\.efhc-admin-shell\[data-admin-page-marker="ADM-13"\] \.efhc-admin-ads-editor-card/);
  for (const route of ["/admin/system", "/admin/diagnostics"]) {
    for (const selector of [
      ".efhc-admin-system-health-cards .efhc-admin-system-health-row",
      ".efhc-admin-system-technical-details",
    ]) assert.ok(group[0].includes(`[data-admin-system-route="${route}"]) ${selector}`));
  }
  assert.equal(group[1].split("}")[0].trim(),
    "border-radius:var(--efhc-admin-row-radius,.78rem);");
  assert.match(system, /rounded-xl border border-\[color:var\(--tg-hint\)\]\/20 px-3 py-2"\s+data-admin-system-installed-version/);
});

test("Ads outer section rounds as section, not an arbitrary utility radius", () => {
  const ads = read("pages/admin/ads.tsx");
  const css = read("styles/admin-theme03-canon.css");
  const primitives = read("styles/admin-primitives.css");
  assert.match(ads, /efhc-admin-ads-analytics-card/);
  assert.match(ads, /efhc-admin-ads-editor-card/);
  assert.match(primitives, /--efhc-admin-ui-radius:14px;/);
  assert.match(primitives, /--efhc-admin-ui-control-radius:12px;/);
  assert.match(css, /\.efhc-admin-shell\[data-admin-page-marker="ADM-13"\] \.efhc-admin-ads-analytics-card\s*\{\s*border-radius:var\(--efhc-admin-ui-radius,14px\);\s*\}/);
});
