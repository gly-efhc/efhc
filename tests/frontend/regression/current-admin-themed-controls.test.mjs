import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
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
 const taskEditor=read("components/admin/AdminTasksEditorPanel.tsx");
 assert.match(taskEditor,/selectedTemplate\.id === "telegram_join"[\s\S]*?<AdminTaskAudiencePicker value=\{form\.audienceLanguages\}/);
 assert.match(taskEditor,/<Modal open=\{open\}[\s\S]*?surface="admin-select"[\s\S]*?data-admin-select-blur="true"[\s\S]*?Все языки[\s\S]*?TASK_AUDIENCE_LANGUAGES\.map/);
 assert.match(read("pages/admin/tasks.tsx"),/closeAdminTaskMenu\(event\.currentTarget\); void toggleTask\(task\)/);
 assert.match(read("lib/tasks/adminTaskMenu.ts"),/target\.closest\("details\.efhc-admin-task-more"\)\?\.removeAttribute\("open"\)/);
 const helper=read("components/admin/adminSelectChoice.ts").replace(/^export /gm,"");
 const {commitAdminSelectChoice}=runInNewContext(compileTestSnippet(helper)+"\n({commitAdminSelectChoice});");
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
test("ADM-00 always exposes both urgent queues; known zero is distinct from unavailable",()=>{
 const page=read("pages/admin/index.tsx"),css=read("styles/admin-primitives.css");
 const expression=page.match(/const urgentQueues = ([\s\S]*?);\n/);
 assert.ok(expression);
 const actual=overview=>JSON.parse(JSON.stringify(runInNewContext(expression[1],{overview})));
 for(const [overview,counts] of [
  [{ok:true,counters:{withdrawals_waiting:0,vip_nft_waiting:0}},["0","0"]],
  [{ok:true,counters:{withdrawals_waiting:429,vip_nft_waiting:3}},["429","3"]],
  [{ok:true,counters:{withdrawals_waiting:0}},["0","—"]],
  [null,["—","—"]],
  [{ok:false,counters:{withdrawals_waiting:0,vip_nft_waiting:0}},["—","—"]],
  [{ok:true,counters:{withdrawals_waiting:-1,vip_nft_waiting:1.5}},["—","—"]],
 ]){
  const queues=actual(overview);
  assert.deepEqual(queues.map(q=>[q.href,q.label,q.count]),[
   ["/admin/withdrawals","Выплатить",counts[0]],["/admin/vip-nft","Выдать NFT",counts[1]],
  ]);
 }
 assert.match(page,/exitActions=\{urgentQueues\.map\(/);
 assert.match(page,/<Button key=\{href\} href=\{href\} variant="secondary"/);
 assert.match(page,/data-admin-queue-count=\{String\(count\)\}/);
 const rule=css.split('.efhc-admin-actions[data-admin-exit-actions="true"]:has([data-admin-queue]):not(:has([data-app-navigation="exit-admin"])) {')[1]?.split("}")[0];
 assert.match(rule??"",/flex-direction:row;/);assert.match(rule??"",/align-items:center;/);
});
test("ADM-00 uses existing warm whole-number typography for both simple KPIs and only queue counts",()=>{
 const page=read("pages/admin/index.tsx"),css=read("styles/admin-primitives.css"),
  stat=read("components/admin/AdminStatCard.tsx"),decimal=read("components/admin/AdminDecimalText.tsx");
 assert.match(page,/<AdminStatCard label="Пользователи" value=\{homeWholeLabel\(overview\?\.counters\?\.users_total\)\} decimal tone="success"/);
 assert.match(page,/<AdminStatCard label="Активные панели" value=\{homeWholeLabel\(overview\?\.facts\?\.panels_total_active\)\} decimal tone="neutral"/);
 assert.match(page,/<span className="efhc-admin-control-label" ref=\{fitAdminLabel\}>\{label\} <AdminDecimalText value=\{count\} \/><\/span>/);
 assert.match(stat,/props\.decimal && typeof props\.value === "string"[\s\S]*?renderAdminDecimal\(props\.value, true\)/);
 assert.match(decimal,/data-admin-decimal-part="whole"/);
 assert.match(css,/:is\(\[data-admin-route="\/admin"\],\[data-admin-route="\/admin\/bank"\]\) :is\(\[data-admin-decimal-part="whole"\][\s\S]*?\{\s*color:#fff8e8;/);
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
 const {adminDisplayCheckboxKey,readAdminDisplayCheckboxes,writeAdminDisplayCheckboxes}=runInNewContext(compileTestSnippet(code)+"\n({adminDisplayCheckboxKey,readAdminDisplayCheckboxes,writeAdminDisplayCheckboxes});");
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
 assert.deepEqual(actual,[[["/admin/users","Пользователи","finance"],["/admin/bank","Банк EFHC","finance"]],[["/admin/withdrawals","Выплаты","finance"],["/admin/vip-nft","Выдача VIP NFT","commerce"]],[["/admin/shop","Магазин","commerce"],["/admin/tasks","Задания","engagement"]],[["/admin/ads","Рекламные сервисы","engagement"],["/admin/hub","Центр ссылок HUB","engagement"]],[["/admin/panels-referrals","Панели и Рефералы","engagement"],["/admin/backup","Бэкап","system"]],[["/admin/efhc-deposits","Входящие платежи EFHC","finance"],["/admin/bonuses","Аналитика бонусов","analytics"]],[["/admin/reports","Отчёты и журналы","analytics"],["/admin/shop?module=orders","Аналитика заказов","commerce"]],[["/admin/system","Система и диагностика","system"],["/admin/economy","Экономика проекта","analytics"]]]);
 assert.match(page,/<AdminAppButtonGrid items=\{ADMIN_MODULES\} \/>/);
});


test("ADM-00 truncates only displayed amounts but preserves exact percentages",()=>{
 const page=read("pages/admin/index.tsx"),format=read("lib/format.ts");
 const fn=(source,name)=>{const match=source.match(new RegExp("function "+name+"\\([\\s\\S]*?\\n}"));assert.ok(match,name);return match[0];};
 const actual=[fn(format,"normalizeDecimalStr"),fn(format,"formatFixedDown"),fn(page,"homeWholeLabel"),fn(page,"bankPercentLabel")].join("\n");
 const {homeWholeLabel,bankPercentLabel}=runInNewContext(compileTestSnippet(actual)+"\n({homeWholeLabel,bankPercentLabel});");
 for(const [input,expected] of [["6015456.48543504","6015456"],["3984543.51456496","3984543"],["1635046.99999999","1635046"],["0.99999999","0"],["900719925474099299.99999999","900719925474099299"],["0","0"],[null,"—"],["bad","—"]])assert.equal(homeWholeLabel(input),expected);
 assert.equal(bankPercentLabel("60.15999999"),"60.15%");
 assert.equal(bankPercentLabel("39.84999999"),"39.84%");
 assert.match(page,/value=\{homeWholeLabel\(overview\?\.facts\?\.users_total_generated_kwh\)\}/);
 assert.match(page,/value=\{homeWholeLabel\(overview\?\.facts\?\.users_total__main__efhc\)\}/);
 assert.match(page,/<strong[^>]*><AdminDecimalText value=\{facts\.bank_metrics_ready === "1" \? homeWholeLabel\(chart\.amount \|\| "0\.00000000"\)/);
 assert.match(page,/width: bankPercentWidth\(chart\.percent\)/);
});

test("ADM-00 six cards share geometry and exact warm-white percentages sit above progress",()=>{
 const page=read("pages/admin/index.tsx"),css=read("styles/admin-primitives.css");
 assert.match(page,/<div className="efhc-admin-home-metrics">[\s\S]*?data-admin-business-summary="true"[\s\S]*?data-admin-home-bank-charts=/);
 assert.match(page,/<span>\{chart\.label\}<\/span>\s*<strong[^>]*>[\s\S]*?<\/strong>\s*<b>\{facts\.bank_metrics_ready === "1" \? bankPercentLabel\(chart\.percent\) : "—"\}<\/b>\s*<div aria-label=/);
 const rule=selector=>{const block=css.split(selector+" {")[1]?.split("}")[0];assert.ok(block,selector);return block;};
 const prefix='.efhc-independent-shell[data-interface-app-mode="admin"] .efhc-admin-shell[data-admin-page-marker="ADM-00"] ';
 const grid=rule(prefix+".efhc-admin-home-metrics");
 assert.match(grid,/grid-template-columns:repeat\(2,minmax\(0,1fr\)\)/);
 assert.match(grid,/grid-auto-rows:1fr;/);
 assert.match(grid,/row-gap:var\(--efhc-admin-home-gap\)/);
 assert.match(css,/--efhc-admin-home-gap:calc\(var\(--spacing,\.25rem\) \* 3\);/);
 assert.match(grid,/column-gap:var\(--efhc-admin-home-gap\)/);
 assert.match(rule(prefix+".efhc-admin-home-bank-charts article > b"),/color:#fff8e8;/);
 assert.match(rule(prefix+".efhc-admin-home-bank-charts article > b"),/font-size:\.58rem;/);
 assert.match(rule(prefix+".efhc-admin-home-bank-charts article > strong"),/font-size:\.86rem;/);
 assert.match(rule(prefix+".efhc-admin-home-bank-charts article > span"),/font-size:\.58rem;/);
});
