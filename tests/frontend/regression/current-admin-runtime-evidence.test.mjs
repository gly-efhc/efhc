import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const root = new URL("../../../frontend/src/", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");
const {normalizeAdminRuntimeEvidence, formatRuntimeUptime, formatRuntimeLatency,
  formatRuntimeCount, formatAdminInstalledVersion} = sourceRuntime().load("lib/adminRuntimeEvidence");

test("runtime evidence uses actual measurements and reports unavailable values", () => {
  const unknown = normalizeAdminRuntimeEvidence(null);
  assert.equal(unknown.totalRequests, null);
  assert.equal(unknown.latencyP95, null);
  assert.equal(unknown.alerts, null);
  const empty = normalizeAdminRuntimeEvidence({request_metrics:{
    total_requests:0,sample_count:0,recent_4xx:0,recent_5xx:0,latency_ms:{p95:0},
  },alerts:[],deployment:{build_sha:"unavailable",image_digest:"unavailable"}});
  assert.equal(empty.totalRequests,0);
  assert.equal(empty.latencyP95,null);
  assert.equal(empty.recent5xx,null);
  assert.equal(empty.buildSha,null);
  assert.equal(empty.alerts.length,0);
  const actual = normalizeAdminRuntimeEvidence({
    ok:false,generated_at:"2026-12-31T13:00:00+00:00",request_metrics:{
      total_requests:2000,sample_count:1000,uptime_sec:90061,recent_4xx:9,recent_5xx:50,
      latency_ms:{p50:0,p95:1600,p99:3000,max:6000},
    },alerts:[{id:"HTTP_5XX_RATIO_HIGH",severity:"critical",value:.05}],
    deployment:{environment:"prod",build_sha:"abc",image_digest:"sha256:123"},
  });
  assert.equal(actual.reportedOk,false);
  assert.equal(actual.uptimeSec,90061);
  assert.equal(actual.latencyP50,0);
  assert.equal(actual.latencyP95,1600);
  assert.equal(actual.recent5xx,50);
  assert.equal(actual.alerts[0].severity,"critical");
  assert.equal(actual.alerts[0].id,"HTTP_5XX_RATIO_HIGH");
  assert.equal(actual.imageDigest,"sha256:123");
  assert.equal(formatRuntimeUptime(actual.uptimeSec),"1 дн. 1 ч 1 мин.");
  assert.equal(formatRuntimeLatency(null),"—");
  assert.equal(formatRuntimeLatency(actual.latencyP50),"0 мс");
  assert.equal(formatRuntimeCount(0),"0");
  const malformed=normalizeAdminRuntimeEvidence({request_metrics:{
    total_requests:"21",sample_count:100,recent_4xx:-1,latency_ms:{p95:Infinity},
  },alerts:[null]});
  assert.equal(malformed.totalRequests,null);
  assert.equal(malformed.recent4xx,null);
  assert.equal(malformed.latencyP95,null);
  assert.equal(malformed.alerts.length,1);
  assert.equal(malformed.alerts[0].id,null);
});

test("collapsed technical details make one owner-scoped pull and no mock charts", () => {
  const outer = read("components/admin/AdminTechnicalDiagnosticsEvidence.tsx");
  const runtime = read("components/admin/AdminRuntimePosturePanel.tsx");
  const boundary = read("components/admin/AdminDiagnosticsTechnicalBoundaryPanel.tsx");
  assert.match(outer, /<details/);
  assert.match(outer, /<AdminRuntimePosturePanel active=\{open\}/);
  assert.match(runtime, /\/admin\/observability\/health", "GET", \{\}, "live"/);
  assert.equal((runtime.match(/request<unknown>\(/g) ?? []).length,1);
  assert.match(runtime, /!active \|\| ctx\.isAdmin !== true \|\| !owner \|\| !proof/);
  assert.match(runtime, /getAdminDisplayProof\(owner\) === proof/);
  assert.match(runtime, /role="alert" data-admin-feedback="error"/);
  assert.match(runtime, /последней выборке процесса, не за сутки/);
  assert.match(boundary, /reportedOk === false/);
  assert.doesNotMatch(outer + runtime + boundary, /setInterval|setTimeout|chartPath|<svg|<SurfaceFactsStrip|\/hub\/efhc-handoff|\/shopfront\/create-intent/);
  assert.doesNotMatch(runtime, /request_metrics\.[\w]+ \|\| 0/);
});

test("TEST target beta is separate from actual installed RELEASE version", () => {
  const policy = JSON.parse(readFileSync(new URL("../RELEASE.json", root), "utf8"));
  const target = policy.sfx_target_version;
  const series = policy.sfx_target_series;
  assert.match(series, /^0[0-9]{3}$/);
  assert.notEqual(series, "0000");
  assert.match(target, /^(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})$/);
  const display = (build, loading=false) => formatAdminInstalledVersion(build, target, loading, series);
  assert.equal(display({mode:"test",version:null,revision:"a".repeat(40)}), `${target}.${series.slice(1)} β`);
  assert.equal(display({mode:"sfx",version:"1.0.1",revision:"b".repeat(40)}), "1.0.1");
  assert.equal(display({mode:"sfx",version:"1.0.0"}), "1.0.0");
  assert.equal(display({mode:"unknown",version:target}), "—");
  assert.equal(display({mode:"sfx",version:"0.0.0"}), "—");
  assert.equal(display({mode:"sfx",version:"175.48",revision:"b".repeat(40)}), "—");
  assert.equal(display({mode:"sfx",version:"1.0.2 β"}), "—");
  assert.equal(display(null), "—");
  assert.equal(display({mode:"test"},true), "…");
  assert.equal(formatAdminInstalledVersion({mode:"test"}, "invalid", false, series), "—");
  for (const invalidSeries of [undefined, null, "0000", "006", "1000", "bad", 6]) {
    assert.equal(formatAdminInstalledVersion({mode:"test"}, target, false, invalidSeries), "—");
  }
  // A TEST series must never masquerade as the installed RELEASE series.
  assert.equal(display({mode:"sfx",version:"1.0.2"}), "1.0.2");
  assert.equal(display({mode:"sfx",version:"1.0.2",series:"0005"}), "1.0.2.005");
  assert.equal(display({mode:"sfx",version:"1.0.2",series:"0006"}), "1.0.2.006");
  for (const invalid of ["0000","006","1000","0006 β",null]) {
    assert.equal(display({mode:"sfx",version:"1.0.2",series:invalid}), "1.0.2");
  }
  assert.equal(display({mode:"sfx",version:"1.0.2.006"}), "—");
});


test("TON provider health replaces only the visible application card", () => {
  const dashboard = readFileSync(new URL("../../../frontend/src/components/admin/AdminSystemHealthDashboardRuntime.tsx", import.meta.url), "utf8");
  const credentials = readFileSync(new URL("../../../frontend/src/components/admin/AdminTonProviderCredentials.tsx", import.meta.url), "utf8");
  const page = readFileSync(new URL("../../../frontend/src/features/admin/AdminSystemDiagnosticsPage.tsx", import.meta.url), "utf8");
  assert.match(dashboard, /apiRequest<BasicHealth>\("\/api\/health", "GET"\)/);
  assert.doesNotMatch(dashboard, /label: "Приложение"/);
  assert.equal((dashboard.match(/data-admin-ton-health>/g) || []).length, 1);
  assert.match(dashboard, /<ProviderStatusRow label="TON API" provider=\{snapshot\.providers\?\.tonapi\}/);
  assert.match(dashboard, /<ProviderStatusRow label="TON Center" provider=\{snapshot\.providers\?\.toncenter\}/);
  assert.match(dashboard, /working: "Работает", not_configured: "Не настроен"/);
  assert.match(dashboard, /access_error: "Ошибка доступа"/);
  assert.match(dashboard, /apiRequest<ProviderHealthSnapshot>\("\/admin\/ton-credentials", "GET"\)/);
  assert.match(credentials, /endpoint \+ "\?check=true"/);
  assert.match(credentials, /onHealthUpdated\?\.\(\)/);
  assert.match(page, /credentialRevision=\{credentialRevision\}/);
});
