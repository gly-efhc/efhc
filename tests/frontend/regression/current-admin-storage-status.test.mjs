import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const root = new URL("../../../frontend/src/", import.meta.url);
const read = path => readFileSync(new URL(path, root), "utf8");
const ts = "2026-12-30T00:00:00Z";
const volume = (source, occupied, available) => ({
  source, observed_at: ts,
  total_bytes: String(occupied + available), occupied_bytes: String(occupied),
  available_bytes: String(available), reserved_bytes: "0",
});
const baseline = {
  observed_at: ts, database_storage_relation: "unknown", database_bytes: "9007199254740993",
  application_storage: volume("application_filesystem", 9500, 500), postgresql_storage: null,
  database_quota:null, database_capacity_source:null, database_capacity_bytes: null, database_usage_basis_points: null, database_level: null,
  growth_24h: null, growth_7d: null, growth_30d: null, average_daily_growth_bytes: null,
  forecast_to_80_days: null, forecast_to_90_days: null,
};
const local = (size, free, bp, level) => ({
  ...baseline, database_storage_relation: "local", database_bytes: String(size),
  postgresql_storage: volume("postgresql_volume", size + 4000, free),
  database_capacity_source:"postgresql_volume",database_capacity_bytes: String(size + free), database_usage_basis_points: bp, database_level: level,
});
const growth = (hours, delta) => ({
  delta_bytes: String(delta), from_observed_at: new Date(Date.parse(ts)-hours*3600000).toISOString(),
  to_observed_at: ts, elapsed_seconds: hours*3600,
});

test("database capacity excludes unrelated occupied disk and never derives remote pressure", () => {
  const {parseAdminStorageStatus, formatStorageBytes} = sourceRuntime().load("lib/adminStorageStatus");
  const unknown = parseAdminStorageStatus(baseline);
  assert.equal(unknown.database_bytes,"9007199254740993");
  assert.equal(unknown.application_storage.occupied_bytes,"9500");
  assert.equal(unknown.database_level,null);
  assert.equal(unknown.database_usage_basis_points,null);
  for (const [size, free, bp, level] of [
    [7999,2001,7999,"normal"],[8000,2000,8000,"warning"],
    [8999,1001,8999,"warning"],[9000,1000,9000,"critical"],[10000,0,10000,"critical"],
  ]) {
    const parsed = parseAdminStorageStatus(local(size,free,bp,level));
    assert.equal(parsed.database_capacity_bytes,"10000");
    assert.equal(parsed.database_level,level);
    assert.equal(parsed.database_usage_basis_points,bp);
  }
  const precise = {...baseline, database_storage_relation:"local", database_bytes:"9007199254740993",
    postgresql_storage:{source:"postgresql_volume",observed_at:ts,occupied_bytes:"9007199254744993",
      available_bytes:"9007199254740993",total_bytes:"18014398509485986",reserved_bytes:"0"},
    database_capacity_source:"postgresql_volume",database_capacity_bytes:"18014398509481986",database_usage_basis_points:5000,database_level:"normal"};
  assert.equal(parseAdminStorageStatus(precise).database_capacity_bytes,"18014398509481986");
  const zeroFree = {...local(0,0,null,null),database_capacity_source:null,database_capacity_bytes:null};
  assert.equal(parseAdminStorageStatus(zeroFree).database_level,null);
  const unknownTrend = {...baseline,growth_24h:growth(25,100),average_daily_growth_bytes:"96"};
  assert.equal(parseAdminStorageStatus(unknownTrend).forecast_to_80_days,null);
  const observed = {...local(8000,2000,8000,"warning"),
    growth_24h:growth(24,1000),growth_7d:growth(168,7000),growth_30d:growth(720,6000),
    average_daily_growth_bytes:"200",forecast_to_80_days:0,forecast_to_90_days:5};
  // sourceRuntime executes the parser in a separate VM realm. Compare the
  // full structured result without crossing realm-specific prototypes.
  assert.deepEqual(structuredClone(parseAdminStorageStatus(observed)),observed);
  const shrinking = {...local(8000,2000,8000,"warning"),growth_24h:growth(24,-1024),
    average_daily_growth_bytes:"-1024"};
  assert.equal(parseAdminStorageStatus(shrinking).forecast_to_90_days,null);
  assert.equal(formatStorageBytes("0",true),"0 B");
  assert.equal(formatStorageBytes("-1024",true),"−1.0 KiB");
  assert.equal(formatStorageBytes("1024",true),"+1.0 KiB");
  const MiB=1024*1024;
  const quotaSample={...baseline,database_storage_relation:"external",database_bytes:String(200*MiB),
    database_quota:{source:"neon_branch_quota",observed_at:ts,limit_bytes:String(1024*MiB),
      logical_size_bytes:String(220*MiB),available_bytes:String(804*MiB)},
    database_capacity_source:"neon_branch_quota",database_capacity_bytes:String(1004*MiB),
    database_usage_basis_points:1992,database_level:"normal",growth_24h:growth(24,20*MiB),
    average_daily_growth_bytes:String(20*MiB),forecast_to_80_days:31,forecast_to_90_days:36};
  assert.deepEqual(structuredClone(parseAdminStorageStatus(quotaSample)),quotaSample);
  for (const bad of [
    {...baseline,database_bytes:1},
    {...baseline,database_usage_basis_points:9500,database_level:"critical"},
    {...local(9000,1000,9000,"normal")},
    {...local(9000,1000,9000,"critical"),database_capacity_bytes:"14000"},
    {...local(9000,1000,9000,"critical"),postgresql_storage:{...volume("postgresql_volume",13000,1000),available_bytes:"0"}},
    {...observed,growth_24h:growth(10,1000)},
    {...observed,average_daily_growth_bytes:"1000"},
    {...observed,forecast_to_90_days:1},
    {...baseline,postgresql_storage:volume("postgresql_volume",9000,1000)},
    {...baseline,growth_24h:growth(24,1000),average_daily_growth_bytes:"1000",forecast_to_90_days:1},
    {...quotaSample,database_storage_relation:"unknown"},
    {...quotaSample,database_capacity_source:"postgresql_volume"},
    {...quotaSample,database_quota:{...quotaSample.database_quota,available_bytes:"1"}},
    {...quotaSample,database_quota:{...quotaSample.database_quota,observed_at:"2026-12-29T22:54:00Z"}},
    {...quotaSample,postgresql_storage:volume("postgresql_volume",9500,500)},
  ]) assert.throws(()=>parseAdminStorageStatus(bad));
});

test("one storage card uses verified owner display proof, exact server timestamps and no raw disk pressure", () => {
  const card=read("components/admin/AdminStorageStatusCard.tsx");
  assert.match(card,/PostgreSQL/);
  assert.match(card,/SSD сервера/);
  assert.match(card,/Рост за 24 ч/);
  assert.match(card,/Рост за 7 дней/);
  assert.match(card,/Рост за 30 дней/);
  assert.match(card,/Среднесуточный рост/);
  assert.match(card,/data\.database_usage_basis_points/);
  assert.match(card,/До 80%/);
  assert.match(card,/До 90%/);
  assert.match(card,/SSD базы не подтверждён/);
  assert.match(card,/Квота Neon \(TEST\)/);
  assert.match(card,/Логическое ограничение, не физический SSD/);
  assert.match(card,/data\.observed_at/);
  assert.match(card,/getAdminDisplayProof\(owner\) === proof/);
  assert.match(card,/proof && snapshot\?\.proof === proof \? snapshot\.data : null/);
  assert.match(card,/setSnapshot\(previous => previous\?\.proof === proof \? previous : null\)/);
  assert.match(card,/cachedAdminView\(owner\) === "readonly"/);
  assert.doesNotMatch(card,/Date\.now\(\)|new Date\(\)(?!\.)/);
  assert.match(card,/ADMIN_STORAGE_STATUS_PATH[\s\S]*?"GET", \{\}, refreshRevision \? "display-refresh" : "page"/);
  assert.doesNotMatch(card,/Render|SSD PostgreSQL|setInterval\(|["'](?:POST|PUT|PATCH|DELETE)["']/);
  assert.match(card,/return \(\) => \{ active = false; \}/);
  assert.match(read("features/admin/AdminSystemDiagnosticsPage.tsx"),
    /<AdminStorageStatusCard refreshRevision=\{refreshRevision\}/);
  assert.match(read("queries/useAdminLinkedTransport.ts"), /path === ADMIN_STORAGE_STATUS_PATH/);
});
