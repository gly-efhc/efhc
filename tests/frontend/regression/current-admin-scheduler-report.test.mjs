import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const read=p=>readFileSync(new URL("../../../frontend/src/"+p,import.meta.url),"utf8");
test("detailed scheduler indicator uses actual scheduler evidence, never legacy TON watcher age",()=>{
  const page=read("components/admin/AdminSystemHealthDashboardRuntime.tsx");
  assert.match(page,/snapshot\.runtime\?\.background/);
  assert.doesNotMatch(page,/snapshot\.runtime\?\.watcher/);
  assert.doesNotMatch(page,/key: "scheduler"|Фоновая обработка/);
  assert.match(page,/background=\{snapshot\.runtime\?\.background\}/);
  assert.match(page,/network=\{snapshot.runtime\?\.network_collection\}/);
  assert.doesNotMatch(page,/setInterval\(/);
  const ui=read("components/admin/AdminSchedulerReport.tsx");
  assert.match(ui,/schedulerStatus\(background\?\.status\)/);
  assert.match(ui,/schedulerDate\(background\?\.last_heartbeat\)/);
  assert.match(ui,/jobs_failed/);
  assert.match(ui,/jobs_skipped/);
  assert.match(ui,/jobs_not_due/);
  assert.match(ui,/jobs_backoff/);
  assert.match(ui,/missed_launch/);
  assert.match(ui,/last_attempt_at/);
  assert.match(ui,/last_verified_at/);
  assert.match(ui,/recent_attention/);
  assert.match(ui,/error_code/);
  assert.match(ui,/schedulerCount\(value as number \| null \| undefined\)/);
  assert.match(ui,/value != null && Number.isSafeInteger\(value\) && value >= 0/);
  assert.doesNotMatch(ui,/setInterval\(|POST|PUT|PATCH|DELETE/);
});
test("history is manual and requests only existing authorized runtime read",()=>{
  const page=read("components/admin/AdminSystemHealthDashboardRuntime.tsx");
  assert.match(page,/history_hours=\$\{hours\}/);
  assert.match(page,/apiRequest<RuntimeHealth>\(runtimePath\(hours\), "GET"\)/);
  assert.match(page,/generation.current === requestId/);
  const ui=read("components/admin/AdminSchedulerReport.tsx");
  for(const hours of [24,168,720]) assert.match(ui,new RegExp("hours:\\s*"+hours));
  assert.match(ui,/h.hours===historyHours/);
});

test("OWNER replaced the duplicate verdict with real installed version, retaining the database checks and OWNER provider card",()=>{
  const page=read("components/admin/AdminSystemHealthDashboardRuntime.tsx");
  assert.doesNotMatch(page,/data-admin-system-overall-summary|Четыре проверки, которые отвечают на вопрос|Можно работать/);
  assert.match(page,/data-admin-system-installed-version/);
  assert.match(page,/snapshot\.runtime\?\.installed_build/);
  assert.match(page,/rounded-xl border border-\[color:var\(--tg-hint\)\]\/20 px-3 py-2"\s+data-admin-system-installed-version/);
  assert.match(page,/<span className="text-sm efhc-text-muted">VERSION EFHC SFX<\/span>/);
  assert.match(page,/formatAdminInstalledVersion\(/);
  assert.match(page,/releaseIdentity\.sfx_target_version/);
  assert.doesNotMatch(page,/\.revision|\.slice\(0,\s*8\)/);
  assert.doesNotMatch(page,/VERSION · EFHC|versionLabel/);
  assert.doesNotMatch(page,/1\.0\.1/);
  for(const key of ["db","schema"]) assert.match(page,new RegExp('key: "'+key+'"'));
  assert.doesNotMatch(page,/key: "app"/);
  assert.match(page,/apiRequest<BasicHealth>\("\/api\/health", "GET"\)/);
  assert.equal((page.match(/data-admin-ton-health>/g) || []).length, 1);
  assert.match(page,/<ProviderStatusRow label="TON API"/);
  assert.match(page,/<ProviderStatusRow label="TON Center"/);
  assert.match(page,/rows\.map\(\(row\)/);
  assert.match(page,/Последняя проверка:/);
  assert.match(page,/Проверить снова/);
  assert.match(page,/<AdminSchedulerReport/);
});


test("OWNER scheduler history uses the in-app period selector and static themed frame",()=>{
  const ui=read("components/admin/AdminSchedulerReport.tsx");
  const css=read("styles/admin-primitives.css");
  assert.doesNotMatch(ui,/<select\b/);
  assert.match(ui,/<AdminThemedSelect className="efhc-admin-scheduler-period" aria-label="Период журнала планировщика"/);
  assert.match(ui,/disabled=\{historyLoading\}/);
  assert.match(ui,/if\(choice\) onHistory\(choice.hours\)/);
  const frame=css.split('[data-admin-scheduler-report="true"] .efhc-admin-scheduler-period {')[1]?.split("}")[0];
  assert.ok(frame);
  assert.match(frame,/block-size:var\(--efhc-admin-ui-action-height,40px\)/);
  assert.match(frame,/border:1px solid var\(--efhc-admin-canon-border\)!important/);
  assert.match(frame,/border-radius:var\(--efhc-admin-ui-control-radius,12px\)!important/);
  assert.match(frame,/outline:none!important; transform:none!important; opacity:1!important/);
});

test("scheduler history keeps one disclosure frame and separator-only expandable run rows",()=>{
  const ui=read("components/admin/AdminSchedulerReport.tsx");
  const history=ui.split('<summary className="cursor-pointer">История запусков и ошибок</summary>')[1];
  assert.ok(history);
  assert.match(ui,/<details className="rounded-xl border border-\[color:var\(--tg-hint\)\]\/20 p-3">\s*<summary className="cursor-pointer">История запусков и ошибок<\/summary>/);
  const row=history.match(/h\.recent_attention\?\.map\(\(run,i\)=><details[^\n]+className="([^"]+)"/);
  assert.ok(row,"history run must remain expandable");
  assert.match(row[1],/(?:^| )border-t(?: |$)/);
  assert.doesNotMatch(row[1],/(?:^| )(?:rounded(?:-\S+)?|border)(?: |$)/);
  assert.match(history,/<summary className="cursor-pointer text-sm">\{schedulerDate\(run.started_at\)\}/);
  assert.match(history,/run\.run_error_code\?<Row label="Ошибка" value=\{run.run_error_code\}\/>:null/);
  assert.match(history,/<JobList jobs=\{run.jobs\}\/>/);
});
