import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("../../../", import.meta.url));
const frontend = path.join(root, "frontend");
const read = p => readFileSync(path.join(frontend,p), "utf8");
function files(dir) {
  return readdirSync(dir,{withFileTypes:true}).flatMap(entry =>
    entry.isDirectory() ? files(path.join(dir,entry.name)) : [path.join(dir,entry.name)]);
}
test("approved retired strings have no frontend consumers and reset labels remain", () => {
  const retired=["ads.no_campaigns_detail","ranks.table_empty"];
  for (const filename of files(path.join(frontend,"src")).filter(name => /\.[cm]?[jt]sx?$/.test(name))) {
    const text=readFileSync(filename,"utf8");
    for(const key of retired) assert.ok(!text.includes(key),filename+": "+key);
  }
  for(const filename of files(path.join(frontend,"public","locale")).filter(name => name.endsWith(".json"))) {
    const catalog=JSON.parse(readFileSync(filename,"utf8"));
    for(const key of retired) assert.ok(!(key in catalog),filename+": "+key);
    for(const key of ["pwa.clear_public_label","pwa.clear_public_button","pwa.clear_public_done","pwa.clear_public_failed"])
      assert.ok(typeof catalog[key]==="string" && catalog[key].length>0,filename+": "+key);
  }
});
test("approved removals retain panel metrics and archive count",()=>{
  const analytics=read("src/components/admin/AdminPanelsAnalyticsRuntime.tsx");
  const obligations=read("src/components/admin/AdminPanelsObligationsRuntime.tsx");
  assert.doesNotMatch(analytics,/Средняя жизнь|avgLifetime/);
  assert.match(analytics,/label="Активные"/);
  assert.match(analytics,/label="Сгенерировано"/);
  assert.doesNotMatch(obligations,/Обычный архив, без мёртвых Панелей/);
  assert.match(obligations,/value=\{model.deactivatedTotal\}/);
  assert.match(read("src/components/admin/AdminPanelsDashboardRuntime.tsx"),/onRefresh=\{props.onRefresh\}/);
});
test("settings reset retains its original handler and safety boundary",()=>{
  const settings=read("src/components/profile/ProfileSettingsDialog.tsx");
  const reset=read("src/lib/fullPwaReset.ts");
  assert.match(settings,/await resetEfHcApplication\(queryClient\)/);
  assert.match(settings,/data-pwa-clear-public-cache="true"/);
  assert.match(reset,/AUTH_SESSION_STORAGE_KEY/);
  assert.match(reset,/GUEST_RESUME_STORAGE_KEY/);
  assert.match(reset,/EFHC_RESET_PENDING_PAYMENT/);
  assert.match(reset,/EFHC_RESET_PENDING_PAYOUT/);
  assert.match(reset,/registration.unregister\(\)/);
});

test("Q1132 removes the visible panels refresh text without removing its accessible action", () => {
  const dashboard=read("src/components/admin/AdminPanelsDashboardRuntime.tsx");
  assert.doesNotMatch(dashboard,/Обновить panels/);
  assert.match(dashboard,/onRefresh=\{props.onRefresh\}/);
  assert.match(dashboard,/disabled=\{props.loading\}/);
  assert.match(dashboard,/<span aria-hidden="true">↻<\/span>/);
  assert.match(dashboard,/<span className="sr-only">Обновление<\/span>/);
});
