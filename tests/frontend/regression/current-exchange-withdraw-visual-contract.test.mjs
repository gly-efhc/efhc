import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const css = source("../../../frontend/public/exchange-withdraw-material.css");
const registry = source("../../../frontend/src/lib/interfaceVariantRegistry.ts");
const exchange = source("../../../frontend/src/pages/exchange.tsx");
const withdraw = source("../../../frontend/src/pages/withdraw.tsx");

function style(selector) {
  const start = css.lastIndexOf("/* Exchange physical XH-07 uses the standalone three-row KPI layout.");
  assert.ok(start >= 0, "dedicated USER-only visual material must exist");
  const tail = css.slice(start);
  const found = tail.indexOf(selector);
  assert.ok(found >= 0, "missing CSS selector: " + selector);
  const open = tail.indexOf("{", found);
  const close = tail.indexOf("}", open + 1);
  assert.ok(open >= 0 && close > open, "CSS declaration must be closed: " + selector);
  return tail.slice(open + 1, close);
}

test("fourth Exchange template binds to physical XH-07 and owns all three KPI rows", () => {
  assert.match(registry, /"XH-04":"XH-07"/);
  assert.match(exchange, /data-xh=\{heroSurface\.variant\}/);
  assert.match(exchange, /<GameStatsGrid>/);
  assert.equal((exchange.match(/<GameStat\b/g) || []).length, 3);

  const hero = style('.efhc-exchange-shell .efhc-exchange-hero[data-xh="XH-07"] {');
  assert.match(hero, /border-radius:\s*1rem/);
  assert.match(hero, /padding:\s*\.85rem/);
  assert.match(hero, /--efhc-ct-accent-rgb/);
  assert.match(hero, /background-image:\s*radial-gradient/);

  const grid = style('.efhc-exchange-shell .efhc-exchange-hero[data-xh="XH-07"] .efhc-game-stats {');
  assert.match(grid, /grid-template-columns:\s*minmax\(0,1fr\)/);
  const metric = style('.efhc-exchange-shell .efhc-exchange-hero[data-xh="XH-07"] .efhc-game-stat {');
  assert.match(metric, /grid-template-columns:\s*minmax\(0,1fr\) minmax\(0,max-content\)/);
  assert.match(metric, /align-items:\s*center/);
  const value = style('.efhc-exchange-shell .efhc-exchange-hero[data-xh="XH-07"] .efhc-game-stat_value {');
  assert.match(value, /text-align:\s*right/);
  assert.match(value, /tabular-nums/);
});

test("all five Withdraw selections map only to their five physical styles", () => {
  assert.match(registry, /WD:\s*numbered\("WD",\s*5\)/);
  assert.match(registry, /"WD-03":"WD-06"/);
  assert.match(registry, /"WD-04":"WD-10"/);
  assert.match(registry, /"WD-05":"WD-13"/);
  assert.match(withdraw, /data-wd=\{withdrawSurface\.variant\}/);
  assert.doesNotMatch(withdraw, /efhc-withdraw-trust-rail/);
  for (const design of ["WD-02", "WD-06", "WD-10", "WD-13"]) {
    const block = style('.efhc-withdraw-shell[data-wd="' + design + '"] {');
    assert.match(block, /--wd-card:/);
    assert.match(block, /--wd-radius:/);
    assert.match(block, /--wd-shadow:/);
    assert.match(block, /--efhc-ct-accent-rgb/);
  }
  const common = style('.efhc-withdraw-shell[data-wd] {');
  assert.match(common, /--wd-radius:\s*14px/);
  assert.match(common, /--wd-accent:\s*var\(--efhc-ct-accent\)/);
  assert.match(css, /\.efhc-withdraw-shell\[data-wd\] :is\(\s*\.efhc-withdraw-hero,\s*\.efhc-withdraw-create-card,\s*\.efhc-withdraw-requests-history\s*\)/);
});

test("flat Withdraw fourth template keeps no rounded or colored side frame", () => {
  const block = style('.efhc-withdraw-shell[data-wd="WD-10"] {');
  assert.match(block, /--wd-radius:\s*0px/);
  assert.match(block, /--wd-shadow:\s*none/);
  const flat = style('.efhc-withdraw-shell[data-wd="WD-10"] :is(\n  .efhc-withdraw-hero,\n  .efhc-withdraw-create-card,\n  .efhc-withdraw-requests-history\n) {');
  assert.match(flat, /border-inline-color:\s*transparent\s*!important/);
  assert.match(flat, /border-radius:\s*0\s*!important/);
  assert.match(flat, /box-shadow:\s*none\s*!important/);
});

test("fifth Withdraw template has independent CT accent rails, no false invalid styling", () => {
  const block = style('.efhc-withdraw-shell[data-wd="WD-13"] {');
  assert.match(block, /--wd-radius:\s*19px/);
  assert.match(block, /--efhc-ct-accent-rgb/);
  assert.match(css, /\.efhc-withdraw-shell\[data-wd="WD-13"\] \.efhc-withdraw-hero\s*\{\s*box-shadow:\s*inset 0 3px 0 rgba\(var\(--efhc-ct-accent-rgb\)/);
  assert.match(css, /\.efhc-withdraw-shell\[data-wd="WD-13"\] :is\(\s*\.efhc-withdraw-create-card,\s*\.efhc-withdraw-requests-history\s*\)\s*\{\s*box-shadow:\s*inset 3px 0 0 rgba\(var\(--efhc-ct-accent-rgb\)/);
  assert.match(css, /\.efhc-input:not\(\[data-amount-state="invalid"\]\)/);
  assert.match(withdraw, /data-amount-state=\{amountTouched && amountIssue/);
});

test("all physical XH and WD material rules target actual USER main ancestry", () => {
  const marker = 'html[data-interface-app-mode="user"][data-color-theme-id]';
  const rules = css.split(marker).slice(1);
  assert.ok(rules.length >= 20);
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
  assert.ok(css.includes('#efhc-main-content .efhc-withdraw-shell[data-wd="WD-10"] :is('));
  assert.ok(css.includes("border-inline-color: transparent !important;"));
});

test("Exchange keeps canonical XH/XC-only template selection", () => {
  assert.match(registry, /XH:\s*numbered\("XH",\s*6\)/);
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
  const flat = style('.efhc-withdraw-shell[data-wd="WD-10"] .efhc-withdraw-export-card {');
  assert.match(flat, /border-inline-color:\s*transparent/);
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
  const actions = source("../../../frontend/src/styles/ordinary-actions.css");
  assert.match(panel, /setTimeout\(\(\) => setLimitNoticeVisible\(false\), 3000\)/);
  assert.match(panel, /clearTimeout\(timer\)/);
  assert.match(panel, /return overMax;/);
  assert.match(panel, /aria-invalid=\{overMax \|\| \(formatChecked && malformed\)\}/);
  assert.match(panel, /limitNoticeVisible \? "efhc-exchange-limit-hint" : "sr-only"/);
  assert.match(actions, /\.efhc-exchange-limit-hint\s*\{[^}]*color:\s*#e2e8f0;[^}]*border:\s*0;/);
});

test("Exchange amount format is checked after editing and uses the plain timed hint", () => {
  const panel = source("../../../frontend/src/components/ExchangePanel.tsx");
  assert.match(panel, /const malformed = amount !== "" && !amountIsValid/);
  assert.match(panel, /hasFormatNotice = formatChecked && malformed && !props.previewError/);
  assert.match(panel, /onBlur=\{\(\) => setFormatChecked\(true\)\}/);
  assert.match(panel, /const helperText = props.previewError;/);
  assert.match(panel, /if \(!amountIsValid\) return true;/);
});
