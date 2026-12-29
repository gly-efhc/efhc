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

test("Admin display checkbox preferences restore booleans by authenticated Global ID and page", () => {
 const code=read("lib/adminDisplayCheckboxes.ts").replace(/^export /gm,"");
 const {adminDisplayCheckboxKey,readAdminDisplayCheckboxes,writeAdminDisplayCheckboxes}=runInNewContext(stripTypeScriptTypes(code)+"\n({adminDisplayCheckboxKey,readAdminDisplayCheckboxes,writeAdminDisplayCheckboxes});");
 const records=new Map();
 const storage={getItem:key=>records.get(key)??null,setItem:(key,value)=>records.set(key,value)};
 const defaults={total:true,tasks:true,referrals:true,manual:true};
 const ownerA=adminDisplayCheckboxKey("0000000001","bonuses");
 const ownerB=adminDisplayCheckboxKey("0000000002","bonuses");
 const bankA=adminDisplayCheckboxKey("0000000001","bank");
 const readChoices=(key)=>JSON.stringify(readAdminDisplayCheckboxes(storage,key,defaults));
 assert.equal(readChoices(ownerA),JSON.stringify(defaults));
 assert.equal(records.size,0,"restoration does not save defaults");
 const none={total:false,tasks:false,referrals:false,manual:false};
 writeAdminDisplayCheckboxes(storage,ownerA,defaults,none);
 assert.equal(readChoices(ownerA),JSON.stringify(none));
 assert.equal(readChoices(ownerB),JSON.stringify(defaults));
 assert.equal(readChoices(bankA),JSON.stringify(defaults));
 records.set(ownerA,JSON.stringify({total:false,tasks:"false",referrals:0,manual:true,allowWrite:true}));
 assert.equal(readChoices(ownerA),JSON.stringify({...defaults,total:false}));
 records.set(ownerA,"invalid json");
 assert.equal(readChoices(ownerA),JSON.stringify(defaults));
 for(const owner of [null,"","0000000000","bad"]) {
  const key=adminDisplayCheckboxKey(owner,"bonuses");
  assert.equal(key,null);writeAdminDisplayCheckboxes(storage,key,defaults,none);
 }
 assert.equal(records.size,1);
 const blocked={getItem(){throw Error("blocked")},setItem(){throw Error("blocked")}};
 assert.equal(JSON.stringify(readAdminDisplayCheckboxes(blocked,ownerA,defaults)),JSON.stringify(defaults));
 assert.doesNotThrow(()=>writeAdminDisplayCheckboxes(blocked,ownerA,defaults,none));
});
test("Admin bonus total visibility is independent of the percentage denominator", () => {
 const page=read("pages/admin/bonuses.tsx"),bank=read("pages/admin/bank.tsx");
 const panel=read("components/admin/AdminBonusesAnalytics.tsx"),hook=read("hooks/admin/useAdminDisplayCheckboxes.ts");
 assert.match(page,/useAdminDisplayCheckboxes\("bonuses", BONUS_MAP_DEFAULTS\)/);
 assert.match(bank,/useAdminDisplayCheckboxes\("bank", BANK_MAP_DEFAULTS\)/);
 assert.match(panel,/id: "total", label: "Всего начислено"/);
 assert.match(panel,/props\.visibleSources\.total \? \(\s*<div[^>]*data-source="total"/);
 assert.match(panel,/const totalAmount = nonNegativeScaled\(props\.summary\.total_amount\)/);
 assert.match(panel,/percentHundredths\(scaled, totalAmount\)/);
 assert.match(panel,/!props\.visibleSources\.total && !visibleRows\.length/);
 assert.match(hook,/auth\.status === "authenticated" \? auth\.context\?\.global_id/);
});


test("ADMIN home renders the 16 OWNER modules in the approved eight-row order",()=>{
 const page=read("pages/admin/index.tsx");
 const definition=page.match(/const ADMIN_MODULES: AdminAppItem\[\] = (\[[\s\S]*?\]);/);
 assert.ok(definition,"Admin module array");
 const rows=JSON.parse(runInNewContext("JSON.stringify("+definition[1]+")"));
 const actual=Array.from({length:8},(_,i)=>rows.slice(i*2,i*2+2).map(({href,label,category})=>[href,label,category]));
 assert.equal(rows.length,16);
 assert.deepEqual(actual,[[["/admin/users","Пользователи","finance"],["/admin/bank","Банк EFHC","finance"]],[["/admin/withdrawals","Выплаты","finance"],["/admin/vip-nft","Выдача VIP NFT","commerce"]],[["/admin/shop","Магазин","commerce"],["/admin/tasks","Задания","engagement"]],[["/admin/ads","Рекламные сервисы","engagement"],["/admin/hub","Центр ссылок","engagement"]],[["/admin/referrals","Рефералы","engagement"],["/admin/panels","Панели","analytics"]],[["/admin/efhc-deposits","Входящие платежи EFHC","finance"],["/admin/bonuses","Аналитика бонусов","analytics"]],[["/admin/reports","Отчёты и журналы","analytics"],["/admin/shop?module=orders","Аналитика заказов","commerce"]],[["/admin/system","Система и диагностика","system"],["/admin/api-workbench","Admin API Workbench","system"]]]);
 assert.match(page,/<AdminAppButtonGrid items=\{ADMIN_MODULES\} \/>/);
});


test("ADM-00 bank chart percentages are entirely warm white while amounts retain split decimals",()=>{
 const page=read("pages/admin/index.tsx"),css=read("styles/admin-primitives.css");
 assert.match(page,/<b>\{facts\.bank_metrics_ready === "1" \? bankPercentLabel\(chart\.percent\) : "—"\}<\/b>/);
 assert.match(page,/<strong[^>]*><AdminDecimalText value=\{facts\.bank_metrics_ready === "1" \? formatD8ToHuman\(chart\.amount/);
 const rule=css.split('.efhc-independent-shell[data-interface-app-mode="admin"] .efhc-admin-shell[data-admin-page-marker="ADM-00"] .efhc-admin-home-bank-charts article > b {')[1]?.split("}")[0];
 assert.ok(rule);assert.match(rule,/color:#fff8e8;/);
});
