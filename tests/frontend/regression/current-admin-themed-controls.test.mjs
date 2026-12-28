import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { stripTypeScriptTypes } from "node:module";
import { runInNewContext } from "node:vm";
const read = path => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");
const locations = {
 "components/admin/AdminLogsEventsDashboardRuntime.tsx":3,
 "components/admin/AdminTonInboxHumanPanel.tsx":1,
 "components/admin/AdminTasksEditorPanel.tsx":2,
 "features/admin/AdminHubPage.tsx":1,
 "components/admin/AdminVipNftRequestsPanel.tsx":1,
 "pages/admin/bonuses.tsx":0,
 "pages/admin/bank.tsx":1,
 "pages/admin/panels.tsx":1,
 "pages/admin/users.tsx":2,
 "pages/admin/shop.tsx":2,
 "pages/admin/tasks.tsx":1,
};
test("All remaining Admin selectors use the shared accessible themed selection and preserve enabled values", () => {
 for(const [path,n] of Object.entries(locations)){
  const source=read(path);
  assert.equal((source.match(/<AdminThemedSelect\b/g)||[]).length,n,path);
  assert.doesNotMatch(source,/<select\b/,path);
 }
 assert.match(read("pages/admin/tasks.tsx"),/closeAdminTaskMenu\(event\.currentTarget\); void toggleTask\(task\)/);
 assert.match(read("lib/tasks/adminTaskMenu.ts"),/target\.closest\("details\.efhc-admin-task-more"\)\?\.removeAttribute\("open"\)/);
 const helper=read("components/admin/adminSelectChoice.ts").replace(/^export /gm,"");
 const {commitAdminSelectChoice}=runInNewContext(stripTypeScriptTypes(helper)+"\n({commitAdminSelectChoice});");
 const options=[{value:"0",disabled:false},{value:"adsgram",disabled:false},{value:"reserved",disabled:true}];
 const result=[]; const onChange=e=>result.push(e.target.value);
 assert.equal(commitAdminSelectChoice(options,"0","adsgram",false,onChange),true);
 assert.deepEqual(result,["adsgram"]);
 for(const [value,disabled] of [["0",false],["reserved",false],["unknown",false],["adsgram",true]]) assert.equal(commitAdminSelectChoice(options,"0",value,disabled,onChange),false);
 assert.deepEqual(result,["adsgram"]);
 const component=read("components/admin/AdminThemedSelect.tsx");
 assert.match(component,/role="listbox"/);assert.match(component,/role="option"/);
 assert.match(component,/commitAdminSelectChoice\(/);
 const css=read("styles/admin-primitives.css");
 assert.match(css,/\.efhc-admin-themed-select-trigger[\s\S]*?border:1px solid var\(--efhc-admin-canon-border\)/);
});
test("Admin home urgent queue shortcuts are horizontally ordered without changing routing or counters",()=>{
 const page=read("pages/admin/index.tsx"),css=read("styles/admin-primitives.css");
 assert.ok(page.indexOf('label: "Выплатить"')<page.indexOf('label: "Выдать NFT"'));
 assert.match(page,/data-admin-queue-count=\{String\(count\)\}/);
 const rule=css.split('.efhc-admin-actions[data-admin-exit-actions="true"]:has([data-admin-queue]):not(:has([data-app-navigation="exit-admin"])) {')[1]?.split("}")[0];
 assert.match(rule??"",/flex-direction:row;/);assert.match(rule??"",/align-items:center;/);
});
test("Ordinary Admin material uses black plus five percent without stronger borders or gradients",()=>{
 const css=read("styles/admin-active-palette.css");
 assert.match(css,/--efhc-admin-active-plane: color-mix\(in srgb,#000000 95%,var\(--efhc-admin-palette-accent\) 5%\)/);
 const rule=css.split('/* OWNER Q1339: ordinary Admin material')[1]?.split("}")[0]??"";
 assert.match(rule,/ADMIN_SUMMARY_KPI/);assert.match(rule,/efhc-admin-task-minimal-row/);
 assert.match(rule,/background:var\(--efhc-admin-active-plane\)!important/);
 assert.match(rule,/border:1px solid var\(--efhc-admin-canon-border\)!important/);
 assert.match(rule,/box-shadow:none!important/);
});

test("bonus analytics displays the five existing task kinds inside the tasks total without extra provider rows",()=>{
 const page=read("pages/admin/bonuses.tsx"),home=read("pages/admin/index.tsx");
 const panel=read("components/admin/AdminBonusesAnalytics.tsx");
 const templates=read("lib/tasks/templates.ts");
 assert.match(page,/title="Аналитика бонусов"/);
 assert.match(home,/href: "\/admin\/bonuses", label: "Аналитика бонусов"/);
 assert.match(panel,/id: "tasks", label: "За задания", amount: summary\.tasks_amount/);
 assert.match(panel,/row\.id === "tasks" && props\.summary\.task_breakdown/);
 assert.match(panel,/TASK_TEMPLATES\.map\(template =>/);
 for (const kind of ["join_channel","watch_ad","visit","partner_webapp","partner_bot"]) assert.ok(templates.includes('kind: "'+kind+'"'));
 assert.match(panel,/detail\?\.amount \?\? "0"/);
 assert.match(panel,/detail\?\.count \?\? 0/);
 assert.match(page,/useAdminFirstPage<BonusActivity>\([\s\S]*?ADMIN_BONUSES_PATH, queryString, true, periodMs/);
});
