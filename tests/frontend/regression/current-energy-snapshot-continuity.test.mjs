import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const source = (name) => readFileSync(new URL(`../../../frontend/src/${name}`, import.meta.url), "utf8");
const h = sourceRuntime();
const {
  energyElapsedSinceSnapshotMs: elapsedSinceSnapshot,
  energyDisplayProjectionWindowMs: expiresAfter,
  projectEnergyD8: project,
  reconcileEnergyAnchor: reconcile,
  panelDeltaD8,
  projectContinuationD8,
  projectContinuationRateD8,
  generationBreakdownD8,
} = h.load("lib/energyProjection.ts");
const { levelProgressPct } = h.load("lib/energyLevelProgress.ts");

test("Fresh 30-second sync does not rewind the local BASE/VIP counter", () => {
  const serverA = "2026-11-08T12:00:00.000Z";
  const serverB = "2026-11-08T12:00:30.000Z";
  const clientNow = Date.parse(serverA) + 30_500;
  const initial = 100_000_000n;
  for (const perPanelRate of [692n, 741n]) {
    const aggregateRate = perPanelRate * 4n;
    const before = project(
      initial, aggregateRate,
      elapsedSinceSnapshot(serverA, Date.parse(serverA) + 100, clientNow),
    );
    const confirmedB = initial + aggregateRate * 30n;
    const after = project(
      confirmedB, aggregateRate,
      elapsedSinceSnapshot(serverB, Date.parse(serverB) + 100, clientNow),
    );
    assert.equal(before, after, "same timestamp must give the same D8 result at every refetch");
  }
});

test("Offline restart replays elapsed wall time from a persisted server snapshot", () => {
  const serverIso = "2026-11-08T00:00:00.000Z";
  const serverMs = Date.parse(serverIso);
  const fourHoursLater = serverMs + 4 * 3600 * 1000;
  const elapsed = elapsedSinceSnapshot(serverIso, serverMs + 150, fourHoursLater);
  assert.equal(elapsed, 4 * 3600 * 1000);
  const base = 5_000_000_000n;
  const rate = 741n * 5n;
  assert.equal(project(base, rate, elapsed), base + rate * BigInt(4 * 3600));
});

test("Offline projection stops at earliest server-confirmed panel expiry", () => {
  const serverIso = "2026-11-08T00:00:00.000Z";
  const expiryIso = "2026-11-08T00:30:00.000Z";
  const elapsed = elapsedSinceSnapshot(serverIso, Date.parse(serverIso), Date.parse(serverIso) + 4 * 3600 * 1000);
  const safeMs = Math.min(expiresAfter(serverIso, expiryIso), elapsed);
  assert.equal(safeMs, 30 * 60 * 1000);
  assert.equal(project(0n, 692n, safeMs), 692n * 1800n);
});

test("Known client clock skew cannot invent hours of energy from a fresh snapshot", () => {
  const serverIso = "2026-11-08T12:00:00.000Z";
  const clientReceivedAt = Date.parse(serverIso) + 60 * 60 * 1000;
  assert.equal(elapsedSinceSnapshot(serverIso, clientReceivedAt, clientReceivedAt), 0);
  assert.equal(elapsedSinceSnapshot(serverIso, clientReceivedAt, clientReceivedAt + 30_500), 30_500);
  assert.equal(elapsedSinceSnapshot(serverIso, clientReceivedAt, clientReceivedAt - 1), 0);
  assert.equal(elapsedSinceSnapshot("invalid", clientReceivedAt, clientReceivedAt + 60_000), 0);
});

test("Energy replay uses D8 integer math and allows genuine downward server corrections", () => {
  assert.equal(project(100_000_000n, 692n, 1500), 100_001_038n);
  assert.equal(project(100_000_000n, 741n, 1500), 100_001_111n);
  assert.equal(project(100n, 0n, 100_000), 100n);
  assert.equal(project(100n, 692n, -5), 100n);
  assert.equal(project(100n, 692n, Infinity), 100n);
  assert.equal(reconcile({base_scaled: 999n, base_client_ms: 0}, 400n, 250).base_scaled, 400n);
});

test("One projection path is used on hydration, each live tick and all refetches", () => {
  const energy = source("pages/index.tsx");
  const app = source("pages/_app.tsx");
  const snapshot = source("hooks/useSnapshot.ts");
  const snapshotSchema = source("services/snapshot.service.ts");
  assert.ok(energy.includes("s.meta.generation_checkpoint_at_iso ?? s.meta.server_now_iso"), "use committed energy boundary with legacy fallback");
  assert.ok(snapshotSchema.includes("generation_checkpoint_at_iso: z.string().nullable().optional()"), "optional wire compatibility");
  assert.match(energy, /energyElapsedSinceSnapshotMs\(/);
  assert.match(energy, /projectEnergyD8\(/);
  assert.match(energy, /formatFixedDown\(props\.gen_per_sec_effective, 8\)/);
  assert.match(energy, /snapshot_updated_at_ms=\{props\.snapshotUpdatedAt \?\? null\}/);
  assert.match(energy, /Math\.min\(projectUntilMs, elapsedMs\)/);
  assert.match(app, /updatedAt: snapshotUpdatedAt/);
  assert.match(app, /snapshotUpdatedAt=\{snapshotUpdatedAt\}/);
  assert.doesNotMatch(snapshot, /refetchInterval:/);
  assert.doesNotMatch(energy, /rate\s*=\s*0\.00000692/);
});

test("Cycle 0043: both available-kWh displays use one page-entry backend exchange preview", () => {
  const energy = source("pages/index.tsx");
  const app = source("pages/_app.tsx");
  const exchange = source("pages/exchange.tsx");
  const previewHook = source("queries/useExchange.ts");
  const snapshotHook = source("hooks/useSnapshot.ts");

  // Energy must remain SSR-renderable without a provider: the app shell owns
  // the backend request, and Energy only renders the confirmed prop.
  assert.doesNotMatch(energy, /useExchangePreview/);
  assert.match(energy, /available_kwh=\{props\.confirmedAvailableKwh \?\? null\}/);
  assert.match(app, /useExchangePreview\(router\.pathname === "\/"\)/);
  assert.match(app, /confirmedAvailableKwh=\{energyAvailablePreview\.data\?\.available_kwh \?\? null\}/);
  assert.match(energy, /props\.available_kwh === null[\s\S]*?formatFixedDown\(props\.available_kwh, 8\)/);
  assert.doesNotMatch(energy, /toScaled\(props\.available_kwh\)\s*\+\s*\(eLiveScaled\s*-\s*e0ScaledRaw\)/);

  assert.match(exchange, /const availableKwh = preview\?\.available_kwh \?\? null/);
  assert.doesNotMatch(exchange, /snapshotAvailable/);
  // The preview service owns D8 normalization; the page must render the
  // confirmed string directly, including zero, without a second formatter.
  const service = source("services/exchange.service.ts");
  assert.match(service, /const available = readExchangeD8\(value\.available_kwh\)/);
  assert.match(service, /available_kwh: available/);
  assert.match(service, /normalizeExchangePreview\(parseExchangePreviewResponse\(raw\)\)/);
  assert.match(exchange, /value=\{availableKwh \?\? "—"\}/);
  const { readExchangeD8 } = h.load("lib/exchangeAmounts.ts");
  assert.equal(readExchangeD8("1e-8"), "0.00000001");
  assert.equal(readExchangeD8("0"), "0.00000000");
  assert.equal(readExchangeD8("1e-9"), null);
  assert.match(previewHook, /queryKey: queryKeys\.exchange\.preview\(globalId\)/);
  assert.match(previewHook, /enabled: Boolean\(globalId\) && enabled/);
  assert.doesNotMatch(previewHook, /refetchInterval:|refetchOnWindowFocus: "always"|refetchOnReconnect: "always"/);
  assert.match(snapshotHook, /queryKey: queryKeys\.exchange\.preview\(globalId\),\s*refetchType: "active"/);
});

test("Energy level progress uses exact D8 floor", () => {
  const d8 = value => {
    const [integer, fraction = ""] = value.split(".");
    return BigInt(integer) * 100000000n + BigInt(fraction.padEnd(8, "0"));
  };
  const start = d8("7500.00000000");
  const end = d8("10000.00000000");
  for (const [energy, percent] of [
    ["7500.00000000", 0],
    ["8136.22047628", 25],
    ["8750.00000000", 50],
    ["9999.99999999", 99],
  ]) {
    assert.equal(levelProgressPct(d8(energy), start, end, 9), percent, energy);
  }
  assert.equal(levelProgressPct(d8("10000.00000000"), end, d8("15000.00000000"), 10), 0);
  assert.equal(levelProgressPct(d8("20000.00000000"), null, null, 12), 100);
  assert.equal(levelProgressPct(d8("7499.99999999"), start, end, 9), 0);
  assert.equal(levelProgressPct(d8("11000.00000000"), start, end, 9), 100);
  assert.equal(levelProgressPct(d8("8750.00000000"), null, end, 9), 0);
  assert.equal(levelProgressPct(d8("8750.00000000"), start, null, 9), 0);
  assert.equal(levelProgressPct(d8("8750.00000000"), end, start, 9), 0);
  assert.equal(levelProgressPct(d8("8750.00000000"), start, start, 9), 0);

  const energyPage = source("pages/index.tsx");
  assert.match(energyPage, /levelProgressPct\(/);
  assert.match(energyPage, /console\.warn\("EFHC_INVALID_ENERGY_LEVEL_RANGE"/);
});


test("Confirmed per-panel schedule promotes only at expiry and preserves D8 remainder", () => {
  const boundary = 100000000n;
  const panel = (id, expires, vip, remainder = 500000) => ({
    panel_id: String(id), generated_kwh: "0.00000000", remainder,
    expires_at_us: String(boundary + expires),
    vip_from_us: vip === null ? null : String(boundary + vip),
  });
  const initial = panel(1, 2500000n, 0n);
  const next = panel(2, 6000000n, 2500000n);
  const base = panel(3, 6000000n, null);
  const snapshot = {as_of_us: String(boundary), active_panels:[initial,next,base], exchanged_kwh_total:"0.00000000"};
  const elapsed = 4500000n;
  const b = 692n, v = 741n;
  const delta = (baseUs, vipUs) => (500000n + baseUs*b + vipUs*v) / 1000000n;
  assert.equal(panelDeltaD8(initial,boundary,elapsed,v,b,v),delta(0n,2500000n));
  assert.equal(panelDeltaD8(next,boundary,elapsed,v,b,v),delta(2500000n,2000000n));
  assert.equal(panelDeltaD8(base,boundary,elapsed,v,b,v),delta(4500000n,0n));
  assert.equal(projectContinuationD8(100n,snapshot,elapsed,v,b,v),
    100n+delta(0n,2500000n)+delta(2500000n,2000000n)+delta(4500000n,0n));
  assert.equal(projectContinuationRateD8(snapshot,0n,v,b,v),v+2n*b);
  assert.equal(projectContinuationRateD8(snapshot,2500000n,v,b,v),v+b);
  assert.equal(projectContinuationRateD8(snapshot,6000000n,v,b,v),0n);
  const old = {...next, vip_from_us:undefined};
  assert.equal(panelDeltaD8(old,boundary,elapsed,v,b,v),delta(0n,4500000n));
});

test("Existing Panels generation windows show exact mixed group subtotals without changing VIP status", () => {
  const snapshot = {as_of_us:"100", exchanged_kwh_total:"0.00000000", active_panels:
    Array.from({length:130}, (_,i) => ({panel_id:String(i+1), generated_kwh:"0.00000000",
      remainder:0, expires_at_us:"1000000", vip_from_us:i<100?"100":null}))};
  const rows = generationBreakdownD8(130,true,692n,741n,snapshot);
  assert.equal(JSON.stringify(rows,(_,v)=>typeof v==="bigint"?v.toString():v),
    '[{"tier":"VIP","count":100,"subtotal":"74100"},{"tier":"BASE","count":30,"subtotal":"20760"}]');
  assert.equal(rows.reduce((sum,row)=>sum+row.subtotal,0n),94860n);
  assert.equal(projectContinuationRateD8(snapshot,0n,741n,692n,741n),94860n);
  const liveContinuation = {...snapshot, baseRateD8:692n, vipRateD8:741n};
  assert.equal(projectContinuationRateD8(liveContinuation,0n,741n),94860n);
  assert.equal(projectContinuationD8(0n,liveContinuation,1000n,741n),
    projectContinuationD8(0n,snapshot,1000n,741n,692n,741n));
  assert.equal(generationBreakdownD8(130,true,692n,741n,null).length,1);
  assert.equal(generationBreakdownD8(130,false,692n,741n,null)[0].tier,"BASE");
  const panels = source("pages/panels.tsx");
  assert.match(panels,/data-panel-metric=\{metric\}/);
  assert.match(panels,/const mixedContent = generationRows.length === 2/);
  assert.match(panels,/metric: "total"/);
  assert.match(panels,/format8\(fromScaledBigint\(row\.subtotal, 8\)\)/);
  assert.match(panels,/panels-stat-value panels-number">\{generationDisplay\}/);
  assert.match(panels,/value=\{generationDisplay\}/);
  assert.match(panels,/const generationTier = profile\?\.is_vip \? "VIP" : "BASE"/);
});
