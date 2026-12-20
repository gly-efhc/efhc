import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const src = (path) => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");

test("network warning has its own row below the header", () => {
  const layout = src("components/Layout.tsx");
  assert.match(layout, /<GlobalHeader[\s\S]*?onOpenWallet=\{openHeaderWallet\}[\s\S]*?\/>\s*<NetworkStatus t=\{t\} \/>/);
  const banner = src("styles/globals.css").match(/\.efhc-network-status\{([^}]+)\}/)?.[1];
  assert.ok(banner);
  assert.doesNotMatch(banner, /position:\s*(fixed|absolute)|z-index|translate/);
  assert.match(banner, /flex:\s*0 0 auto/);
});

test("offline hints are confirmed and cache purge still requires the worker's release check", () => {
  assert.match(src("components/NetworkStatus.tsx"), /probeAppReachability\(\)\.then/);
  assert.match(src("lib/appReachability.ts"), /pwa-build\.json[\s\S]*?cache: "no-store"/);
  assert.match(src("components/profile/ProfileSettingsDialog.tsx"), /!navigator\.onLine && !\(await probeAppReachability\(\)\)/);
  const reset = src("lib/fullPwaReset.ts");
  assert.doesNotMatch(reset, /navigator\.onLine/);
  assert.match(reset, /EFHC_PWA_FULL_RESET[\s\S]*?result\.status !== "reset-ready"[\s\S]*?clearEfHcResetStorage/);
});
