import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const css = source("../../../frontend/public/exchange-withdraw-material.css");
const registry = source("../../../frontend/src/lib/interfaceVariantRegistry.ts");
const exchange = source("../../../frontend/src/pages/exchange.tsx");
const withdraw = source("../../../frontend/src/pages/withdraw.tsx");

function style(selector) {
  const start = css.lastIndexOf("/* Withdraw material is owned by the actual React hero and Card elements,");
  assert.ok(start >= 0, "dedicated USER-only visual material must exist");
  const tail = css.slice(start);
  const found = tail.indexOf(selector);
  assert.ok(found >= 0, "missing CSS selector: " + selector);
  const open = tail.indexOf("{", found);
  const close = tail.indexOf("}", open + 1);
  assert.ok(open >= 0 && close > open, "CSS declaration must be closed: " + selector);
  return tail.slice(open + 1, close);
}

test("the retired fourth Exchange backing is absent and the three KPI rows stay", () => {
  assert.doesNotMatch(registry, /"XH-04":"XH-07"/);
  assert.doesNotMatch(css, /data-xh="XH-07"/);
  assert.match(exchange, /data-xh=\{heroSurface\.variant\}/);
  assert.match(exchange, /<GameStatsGrid>/);
  assert.equal((exchange.match(/<GameStat\b/g) || []).length, 3);
});

test("Withdraw retains one rounded base and a square sibling with complete outlines",()=>{
 assert.match(registry,/WD:\s*Object\.freeze\(\["WD-01","WD-24","WD-25"\]\)/);
 assert.match(registry,/"WD":\{"WD-24":"WD-01","WD-25":"WD-21"\}/);
 assert.match(withdraw,/data-wd=\{withdrawSurface\.variant\}/);
 assert.doesNotMatch(withdraw,/efhc-withdraw-trust-rail/);
 assert.doesNotMatch(css,/data-wd="WD-(?:02|06|10|13)"/);
 const common=style('.efhc-withdraw-shell[data-wd] {');
 assert.match(common,/--wd-radius:\s*14px/);
 assert.match(common,/--wd-accent:\s*var\(--efhc-ct-accent\)/);
 assert.doesNotMatch(css,/border-inline-color:\s*transparent/);
 const runtime=source("../../../frontend/public/react-runtime-layout.css");
 assert.match(runtime,/data-user-square-page="true"/);
 assert.match(runtime,/\.efhc-withdraw-create-card/);
 assert.match(runtime,/\.efhc-withdraw-requests-history/);
});

test("Withdraw retains amount input validation material",()=>{
  assert.match(css, /\.efhc-withdraw-shell\[data-wd\] \.efhc-input \{\s*border-color: var\(--wd-edge\) !important;/);
  const invalid = style('.efhc-withdraw-shell[data-wd] [data-withdraw-amount-input][data-amount-state="invalid"] {');
  assert.match(invalid, /^\s*color: #ff9099 !important;\s*$/);
  assert.match(css, /\[data-withdraw-amount-input\] \{\s*color: #fff6e3 !important;/);
  assert.match(withdraw, /data-amount-state=\{showAmountIssue/);
  assert.match(withdraw, /const showAmountIssue = amountIssue !== null && amountIssue !== "missing"/);
  assert.doesNotMatch(withdraw, /amountTouched|setAmountTouched/);
});

test("all physical XH and WD material rules target actual USER main ancestry", () => {
  const marker = 'html[data-interface-app-mode="user"][data-color-theme-id]';
  const rules = css.split(marker).slice(1);
  for (const rule of rules) {
    const selector = rule.trimStart();
    assert.ok(
      selector.startsWith("#efhc-main-content .efhc-exchange-shell")
      || selector.startsWith("#efhc-main-content .efhc-withdraw-shell"),
      "WD/XH material rule must not lose to generic CT rules",
    );
  }
  const app = source("../../../frontend/src/pages/_app.tsx");
  assert.ok(app.includes("exchange-withdraw-material.css"));
  assert.ok(css.includes('#efhc-main-content .efhc-withdraw-shell[data-wd] :is('));
  assert.doesNotMatch(css,/border-inline-color:\s*transparent/);
});

test("Exchange keeps canonical XH/XC-only template selection", () => {
  assert.match(registry, /XH:\s*Object\.freeze\(\["XH-01", "XH-03", "XH-06", "XH-02", "XH-05"\]\)/);
  assert.match(registry, /XS:\s*numbered\("XS",\s*1\)/);
  assert.match(registry, /XC:\s*numbered\("XC",\s*1\)/);
  assert.match(registry, /XA:\s*numbered\("XA",\s*1\)/);
  assert.match(registry, /return \["HS", "XH", "XC", "BN"\]/);
  assert.match(exchange, /data-xh=\{heroSurface\.variant\}/);
  assert.match(exchange, /data-xs=\{statsSurface\.variant\}/);
  assert.doesNotMatch(exchange, /efhc-exchange-history-boundary|data-open-profile="history"|section: "history"/);
  assert.match(exchange, /value="1 kWh = 1 EFHC"/);
  assert.doesNotMatch(exchange, /value="1 kWh = 1 EFHCm"/);
  assert.match(exchange, /<ExchangePanel\b/);
  const panel = source("../../../frontend/src/components/ExchangePanel.tsx");
  assert.match(panel, /data-xc=\{cardSurface\.variant\}/);
  assert.match(panel, /data-xa=\{actionSurface\.variant\}/);
  assert.match(panel, /data-exchange-max-action="true"/);
  assert.match(panel, /data-exchange-submit-action="true"/);
});

test("Withdraw keeps the two existing export actions in a dedicated themed card", () => {
  const match = withdraw.match(/<Card\b(?=[^>]*className="efhc-withdraw-export-card")(?=[^>]*data-withdraw-history-export="withdraw-requests-csv-xlsx")[^>]*>([\s\S]*?)<\/Card>/);
  assert.ok(match, "export actions must be grouped inside a separate Card");
  assert.match(match[0], /title=\{t\("history\.export_title"\)\}/);
  for (const format of ["csv", "xlsx"]) {
    assert.ok(match[1].includes('data-history-export="' + format + '-server-side"'));
    assert.ok(match[1].includes('exportWithdrawRequests("' + format + '")'));
    assert.ok(match[1].includes('aria-label={t("history.export_' + format + '")}'));
  }
  const card = style('.efhc-withdraw-shell[data-wd] .efhc-withdraw-export-card {');
  assert.match(card, /border:\s*1px solid var\(--wd-edge\)/);
  assert.match(card, /border-radius:\s*var\(--wd-radius\)/);
  assert.doesNotMatch(css,/data-wd="WD-10"/);
});

test("Withdraw export title exists across all supported catalogs", () => {
  const languages = "da de en es fil fr hi id it ja ko ms pl pt ru sw th tr uk vi".split(" ");
  const paths = [
    ...languages.map((lang) => "../../../frontend/public/locale/" + lang + ".json"),
    "../../../frontend/src/lib/portuguese-brazil.json",
  ];
  for (const path of paths) {
    const entries = JSON.parse(source(path));
    assert.ok(entries["history.export_title"]?.trim(), path);
  }
});
 
test("both MAX buttons stay enabled while their monetary submission guards remain", () => {
  const panel = source("../../../frontend/src/components/ExchangePanel.tsx");
  for (const code of [panel, withdraw]) {
    const max = code.match(/<Button\b[^>]*data-efhc-canon-max="true"[\s\S]*?<\/Button>/);
    assert.ok(max, "MAX uses common runtime paint");
    assert.doesNotMatch(max[0], /\bdisabled\s*=/, "MAX only copies an amount");
  }
  assert.match(panel, /function setMax\(\)\s*\{\s*if \(maxScaled === null\) return;/);
  assert.match(panel, /return overMax;/);
  assert.match(withdraw, /!withdrawAmountOk\s*\|\|\s*!withdrawMinOk/);
});

test("Exchange over-balance hint is temporary, plain, and does not unlock conversion", () => {
  const panel = source("../../../frontend/src/components/ExchangePanel.tsx");
  assert.match(panel, /setTimeout\(\(\) => setLimitNoticeVisible\(false\), 3000\)/);
  assert.match(panel, /clearTimeout\(timer\)/);
  assert.match(panel, /return overMax;/);
  assert.match(panel, /aria-invalid=\{overMax \|\| \(amount !== "" && !amountIsValid\)\}/);
  assert.match(panel, /error=\{hasLimitNotice && limitNoticeVisible \? limitHint : null\}/);
  assert.match(panel, /id="efhc-exchange-limit-sr" className="sr-only"/);
  const fieldFeedback = source("../../../frontend/src/components/ui/FieldFeedback.tsx");
  assert.match(fieldFeedback, /data-exchange-limit-visible=\{exchangeLimit \? "true" : undefined\}/);
  assert.match(fieldFeedback, /data-field-feedback-measure="" aria-hidden="true"/);
});

test("Exchange no longer displays a format warning but still validates the amount", () => {
  const panel = source("../../../frontend/src/components/ExchangePanel.tsx");
  assert.doesNotMatch(panel, /exchange\.amount_invalid_detail/);
  assert.match(panel, /const helperText = props.previewError;/);
  assert.match(panel, /if \(!amountIsValid\) return true;/);
  assert.match(panel, /if \(amountScaled <= 0n\) return true;/);
});


test("OWNER WD21 only changes the summary into two-column divider rows",()=>{
 const list=style('.efhc-withdraw-shell[data-wd="WD-21"] .efhc-withdraw-hero .efhc-withdraw-summary-list {');
 assert.match(list,/border:0!important/);
 const row=style('.efhc-withdraw-shell[data-wd="WD-21"] .efhc-withdraw-summary-row {');
 assert.match(row,/grid-template-columns:minmax\(0,1fr\) minmax\(0,1fr\)/);
 const value=style('.efhc-withdraw-shell[data-wd="WD-21"] .efhc-withdraw-summary-value {');
 assert.match(value,/text-align:right!important/);
});


test("OWNER Exchange uses one localized amount prompt and removes redundant receive row",()=>{
 const panel=source("../../../frontend/src/components/ExchangePanel.tsx");
 assert.doesNotMatch(panel,/exchange\.input_instruction|exchange\.receive_efhcm|data-exchange-preview=/);
 assert.match(panel,/aria-label=\{t\("exchange\.amount_kwh_label"\)\}/);
 assert.match(panel,/props\.onExchange\(normalizedAmount/);
 const expected={"da":"Indtast mængden i kWh","de":"Geben Sie die kWh-Menge ein","en":"Enter the kWh amount","es":"Introduce la cantidad de kWh","fil":"Ilagay ang dami ng kWh","fr":"Saisissez la quantité de kWh","hi":"kWh की मात्रा दर्ज करें","id":"Masukkan jumlah kWh","it":"Inserisci la quantità di kWh","ja":"kWh数量を入力してください","ko":"kWh 수량을 입력하세요","ms":"Masukkan jumlah kWh","nl":"Voer het aantal kWh in","pl":"Wprowadź liczbę kWh","pt":"Introduza a quantidade de kWh","ru":"Введите количество kWh","sw":"Weka kiasi cha kWh","th":"ระบุจำนวน kWh","tr":"kWh miktarını girin","uk":"Введіть кількість kWh","vi":"Nhập số lượng kWh"};
 for(const [lang,label] of Object.entries(expected)){
  const entries=JSON.parse(source("../../../frontend/public/locale/"+lang+".json"));
  assert.equal(entries["exchange.amount_kwh_label"],label,lang);
 }
 assert.equal(JSON.parse(source("../../../frontend/src/lib/portuguese-brazil.json"))["exchange.amount_kwh_label"],"Informe a quantidade de kWh");
});

test("CT02 square create-withdraw sheet and Balance template four preserve independent geometry",()=>{
  const material=source("../../../frontend/public/react-runtime-layout.css");
  const dialog=source("../../../frontend/src/components/ui/ConfirmationDialog.tsx");
  const modal=source("../../../frontend/src/components/ui/Modal.tsx");
  const layout=source("../../../frontend/src/components/Layout.tsx");
  assert.match(withdraw,/confirm\("withdraw", t\("withdraw.confirm_create_title"\), t\("withdraw.confirm_create_detail"\), t\("withdraw.create_request"\), "withdraw-create"\)/);
  assert.match(withdraw,/confirm\("withdraw", t\("withdraw.confirm_cancel_title"\), t\("withdraw.confirm_cancel_detail"\), t\("withdraw.cancel_request"\)\)/);
  assert.match(layout,/setConfirmation\(\{ title, detail, actionLabel, purpose \}\)/);
  assert.match(dialog,/confirmationPurpose=\{props.request\?\.purpose\}/);
  assert.match(modal,/data-confirmation-purpose=\{props.surface === "confirmation" \? props.confirmationPurpose : undefined\}/);
  assert.match(material,/\[data-color-theme-id="CT-02"\]:is\([\s\S]*?\[data-modal-surface="confirmation"\]\[data-confirmation-purpose="withdraw-create"\][\s\S]*?\) > \.efhc-modal-sheet\s*\{\s*border-radius:0!important;/);
  assert.match(material,/html\[data-interface-app-mode="user"\]\[data-user-square-history="true"\][\s\S]*?#profilePage\[data-profile-active-tab="history"\] \.efhc-history-financial-section :is\([\s\S]*?\.efhc-history-balance-row\[data-balance-asset\][\s\S]*?\)\s*\{\s*border-radius:0!important;/);
});


test("Confirmed exchange clears only its submitted draft before balance refresh", () => {
  const panel = source("../../../frontend/src/components/ExchangePanel.tsx");
  const page = source("../../../frontend/src/pages/exchange.tsx");
  const query = source("../../../frontend/src/queries/useExchange.ts");
  assert.match(panel, /props\.onExchange\(normalizedAmount, amountStillSelected, \(\) => \{[\s\S]*?if \(!amountStillSelected\(\)\) return;[\s\S]*?setAmount\(""\);[\s\S]*?setLimitNoticeVisible\(false\)/);
  assert.match(panel, /placeholder="0\.00000000"/);
  assert.match(page, /onConfirmed: \(\) => \{\s*if \(!sameActor \|\| sameActor\(\)\) clearConfirmedAmount\(\);/);
  const success = query.split("onSuccess: async (receipt, variables) =>")[1];
  assert.ok(success.indexOf("variables.onConfirmed?.()") >= 0);
  assert.ok(success.indexOf("variables.onConfirmed?.()") < success.indexOf("queryClient.setQueryData"));
  assert.ok(success.indexOf("variables.onConfirmed?.()") < success.indexOf("queryClient.invalidateQueries"));
  assert.match(panel, /const hasLimitNotice = overMax && !props.previewError;/);
  assert.doesNotMatch(page, /catch \(error: unknown\) \{[\s\S]*?clearConfirmedAmount\(\)/);
});
