import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";

const read = (path) => readFileSync(new URL("../../../" + path, import.meta.url), "utf8");
const byPath = {
  "frontend/src/components/admin/AdminBonusesAnalytics.tsx": [
    "efhc-admin-bank-map_toggles"
  ],
  "frontend/src/components/admin/AdminPanelsObligationsRuntime.tsx": [
    "efhc-admin-panels-map_row",
    "efhc-admin-panels-map_copy",
    "efhc-admin-panels-map_indicator",
    "efhc-admin-panels-map_track",
    "efhc-admin-panels-map"
  ],
  "frontend/src/components/admin/AdminTonInboxHumanPanel.tsx": [
    "efhc-admin-export-controls",
    "efhc-admin-deposits-export",
    "efhc-admin-export-rows",
    "efhc-admin-deposits-export-strip"
  ],
  "frontend/src/components/admin/AdminVipNftRequestsPanel.tsx": [
    "efhc-admin-vip-export"
  ],
  "frontend/src/features/admin/AdminHubPage.tsx": [
    "efhc-admin-hub-list",
    "efhc-admin-hub-row",
    "efhc-admin-hub-row-main",
    "efhc-admin-hub-row-copy",
    "efhc-admin-hub-row-chevron",
    "efhc-admin-hub-position"
  ],
  "frontend/src/pages/admin/ads.tsx": [
    "efhc-admin-ads-summary-secondary",
    "efhc-admin-ads-summary-value",
    "efhc-admin-ads-provider-row-active"
  ],
  "frontend/src/pages/admin/bank.tsx": [
    "efhc-admin-bank-integrity-status",
    "efhc-admin-bank-integrity",
    "efhc-admin-bank-integrity_columns",
    "efhc-admin-bank-integrity_side",
    "efhc-admin-bank-integrity_ratio",
    "efhc-admin-bank-integrity_ratio-reserve",
    "efhc-admin-bank-integrity_ratio-circulation",
    "efhc-admin-bank-integrity_total",
    "efhc-admin-bank-map",
    "efhc-admin-bank-map_toggles",
    "efhc-admin-bank-map_rows",
    "efhc-admin-bank-map_row",
    "efhc-admin-bank-map_copy",
    "efhc-admin-bank-map_amount",
    "efhc-admin-bank-map_amount-whole",
    "efhc-admin-bank-map_amount-fraction",
    "efhc-admin-bank-map_indicator",
    "efhc-admin-bank-map_track",
    "efhc-admin-export-controls",
    "efhc-admin-bank-log-export",
    "efhc-admin-export-rows",
    "efhc-admin-bank-export-strip"
  ],
  "frontend/src/pages/admin/index.tsx": [
    "admin-home-bank-charts"
  ],
  "frontend/src/pages/admin/panels.tsx": [
    "efhc-admin-panel-row",
    "efhc-admin-panels-results",
    "efhc-admin-export-controls",
    "efhc-admin-panels-export",
    "efhc-admin-export-rows",
    "efhc-admin-panels-export-strip"
  ],
  "frontend/src/pages/admin/reports.tsx": [
    "efhc-admin-reports-global-id",
    "efhc-admin-reports-global-id-label"
  ],
  "frontend/src/pages/admin/shop.tsx": [
    "efhc-admin-export-controls",
    "efhc-admin-orders-log-export",
    "efhc-admin-export-rows",
    "efhc-admin-orders-export-strip"
  ],
  "frontend/src/pages/admin/withdrawals.tsx": [
    "efhc-admin-withdrawals-tools",
    "efhc-admin-withdrawals-global-id-label",
    "efhc-admin-withdrawals-export"
  ]
};
const primary = new Set(Object.values(byPath).flat());
const escape = (value) => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const token = (value) => new RegExp("(?<![\\w-])" + escape(value) + "(?![\\w-])", "g");
const activeCss = ["frontend/src/styles/globals.css", "frontend/src/styles/admin-theme03-canon.css"].map(read).join("\n");
const sourceManifest = JSON.parse(read("frontend/src/design-system/css-source-manifest.json"));
const frozen = Object.keys(sourceManifest.stylesheets).map((name) => readFileSync(new URL("../../../frontend/public/" + name, import.meta.url)));
const frozenMain = frozen[0].toString("utf8");
const pairs = new Map();
for (const [, legacy, semantic] of activeCss.matchAll(/:is\(\.([\w-]+),\.([\w-]+)\)/g)) {
  if (legacy.replace(/-v\d+/g, "") === semantic && primary.has(semantic)) {
    const previous = pairs.get(semantic);
    assert.ok(!previous || previous === legacy);
    pairs.set(semantic, legacy);
  }
}
const standalone = new Set(["efhc-admin-ads-summary-value", "efhc-admin-withdrawals-tools"]);
const direct = new Set(["efhc-admin-panels-map_copy","efhc-admin-panels-map_indicator","efhc-admin-panels-map","efhc-admin-hub-list","efhc-admin-hub-row","efhc-admin-bank-integrity-status","efhc-admin-bank-integrity_columns","efhc-admin-bank-integrity_ratio-reserve","efhc-admin-bank-integrity_ratio-circulation","efhc-admin-bank-map_rows","efhc-admin-bank-map_row","efhc-admin-bank-map_amount","efhc-admin-bank-map_indicator","efhc-admin-panels-results"]);

test("every migrated Admin class has one semantic identity and only required source aliases", () => {
  assert.equal(primary.size, 51);
  assert.equal(pairs.size, 35);
  assert.equal(direct.size, 14);
  let frozenAliasCount = 0;
  for (const semantic of primary) {
    const legacy = pairs.get(semantic);
    if (!legacy) {
      assert.ok(standalone.has(semantic) || direct.has(semantic), semantic);
      if (direct.has(semantic)) assert.match(activeCss, token(semantic));
      const inactive = [...new Set([...activeCss.matchAll(/[\w-]+/g)].map(([name]) => name).filter(name => name !== semantic && name.replace(/-v\d+/g, "") === semantic))];
      // Preserve unrelated, historical selector families only if no migrated
      // renderer consumes them. They are not temporary aliases for this DOM.
      for (const name of inactive) for (const path of Object.keys(byPath)) {
        assert.equal(read(path).match(token(name))?.length ?? 0, 0, semantic + " inactive selector still rendered");
      }
      continue;
    }
    if (frozenMain.match(token(legacy))) frozenAliasCount++;
    // A single class in each :is branch preserves original selector specificity.
    const plain = activeCss.split(":is(." + legacy + ",." + semantic + ")").join("");
    assert.equal(plain.match(token(legacy))?.length ?? 0, 0, semantic + " unpaired selector");
  }
  assert.equal(frozenAliasCount, 35);
  for (const [path, names] of Object.entries(byPath)) {
    const source = read(path);
    for (const semantic of names) {
      assert.match(source, token(semantic), path + ": " + semantic);
      const legacy = pairs.get(semantic);
      if (legacy && frozenMain.match(token(legacy))) {
        assert.ok(source.includes(semantic + " " + legacy), semantic + " source alias missing");
      } else {
        const stale = [...source.matchAll(/[\w-]+/g)].some(([name]) => name !== semantic && name.replace(/-v\d+/g, "") === semantic);
        assert.equal(stale, false, semantic + " unnecessary DOM alias");
      }
    }
  }
});

test("label and input are renamed together, and internal Admin marker names are neutral", () => {
  const withdrawals = read("frontend/src/pages/admin/withdrawals.tsx");
  assert.match(withdrawals, /htmlFor="adminWithdrawGlobalId"/);
  assert.match(withdrawals, /id="adminWithdrawGlobalId"/);
  assert.doesNotMatch(withdrawals, /adminWithdrawGlobalIdV\d+/);
  assert.match(read("frontend/src/components/admin/AdminLogsEventsDashboardRuntime.tsx"), /data-admin-log-filter-apply(?=\s|=)/);
  assert.match(read("frontend/src/components/admin/AdminTonInboxHumanPanel.tsx"), /data-admin-deposit-search=/);
});

test("immutable visual authority blobs are unchanged by internal identity migration", () => {
  const hashes = frozen.map((bytes) => createHash("sha1")
    .update("blob " + bytes.length + "\0").update(bytes).digest("hex")).sort();
  assert.deepEqual(hashes, ["39eb6066342749e0d58777c78b62e9e9e047bdf6", "612fddbe63563efac789a49047462f6585862ce4"].sort());
});
