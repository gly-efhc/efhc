import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {createRequire} from "node:module";
import vm from "node:vm";
const require = createRequire(import.meta.url);
const ts = require("typescript");
const root = new URL("../../../frontend/", import.meta.url);
function load(file, deps = {}, globals = {}) {
  const source = readFileSync(new URL(file, root), "utf8");
  const code = ts.transpileModule(source, {compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.React
  }}).outputText;
  const module = {exports: {}};
  vm.runInNewContext(code, {
    exports: module.exports, module,
    require: name => {
      assert.ok(Object.hasOwn(deps, name), "Unexpected dependency: " + name);
      return deps[name];
    }, ...globals
  }, {filename: file});
  return module.exports;
}
const plain = x => JSON.parse(JSON.stringify(x));
const langs = ["ru","en","uk","de","fr","es","it","tr","pl","da","hi","id","sw","pt","ko","ja","fil","ms","th","vi","nl","pt-BR"];
const flat = c => c.sections.flatMap(s => s.subsections.flatMap(ss => ss.items));
const { toFaqCatalog } = load("src/data/faq/catalogs.ts");
const readSource = lang => JSON.parse(readFileSync(new URL("public/faq/" + lang + ".json", root), "utf8"));
const readUi = lang => JSON.parse(readFileSync(new URL(lang === "pt-BR"
  ? "src/lib/portuguese-brazil.json" : "public/locale/" + lang + ".json", root), "utf8"));
const contract = load("src/data/faq/searchContract.ts");
const utils = load("src/data/faq/utils.ts", {"./searchContract": contract});
test("Approved FAQ assets preserve all 15 sections and at least 204 entries per language", () => {
  let ids;
  for (const lang of langs) {
    const source = readSource(lang);
    assert.equal(source.language, lang);
    const vipAnswer = id => source.sections.flatMap(section => section.items).find(item => item.id === id).answer;
    assert.match(vipAnswer("07-06"), /0[.,]00000692/, lang);
    assert.match(vipAnswer("07-06"), /0[.,]00000741/, lang);
    assert.match(vipAnswer("07-06"), /×2/, lang);
    assert.match(vipAnswer("13-06"), /\b100\b/, lang);
    assert.match(vipAnswer("13-06"), /\b200\b/, lang);
    assert.match(vipAnswer("13-06"), /1[., \u00a0\u202f]?000/, lang);
    assert.match(vipAnswer("13-07"), /BASE/, lang);
    const catalog = plain(toFaqCatalog(source, lang));
    const count = source.sections.reduce((n, section) => n + section.items.length, 0);
    assert.ok(count >= 204, lang + " minimum FAQ entries");
    assert.deepEqual(plain(utils.faqCounts(catalog)), {sections:15,subsections:15,items:count});
    assert.deepEqual(catalog.sections.map(s => s.subsections[0]), source.sections);
    const current = flat(catalog).map(item => item.id);
    assert.equal(new Set(current).size, count);
    assert.ok(current.includes("11-23"), lang + " missing Telegram referral invitation");
    assert.ok(!current.includes("14-08"), lang+" removed duplicate");
    if (ids) assert.deepEqual(current, ids, lang);
    ids = current;
    source.sections.forEach((section, index) => {
      assert.equal(section.id, String(index + 1).padStart(2, "0"));
      assert.ok(section.title.trim());
      for (const item of section.items) {
        assert.ok(item.question.trim() && item.answer.trim());
        assert.deepEqual(plain(utils.findFaqItem(catalog,item.id).item), item);
      }
    });
    assert.throws(() => toFaqCatalog(source, "unknown"), /FAQ_SCHEMA_INVALID/);
    assert.throws(() => toFaqCatalog({...source, sections:source.sections.slice(1)}, lang), /FAQ_SCHEMA_INVALID/);
    const tooFew = plain(source);
    let remaining = 203;
    for (const section of tooFew.sections) {
      section.items = section.items.slice(0, remaining);
      remaining -= section.items.length;
    }
    assert.throws(() => toFaqCatalog(tooFew, lang), /FAQ_SCHEMA_INVALID/);
    const extra = plain(source);
    extra.sections.at(-1).items.push({id:"faq-minimum-probe",question:"Additional question",answer:"Additional answer"});
    assert.doesNotThrow(() => toFaqCatalog(extra, lang));
    const duplicate = plain(source);
    duplicate.sections[0].items.push(duplicate.sections[0].items[0]);
    assert.throws(() => toFaqCatalog(duplicate, lang), /FAQ_SCHEMA_INVALID/);
  }
});
test("Actual FAQ search worker and synchronous search agree in all public catalog variants", () => {
  let receive, response;
  load("src/workers/faqSearch.worker.ts", {"../data/faq/searchContract": contract}, {self:{
    addEventListener(type, handler) { assert.equal(type,"message"); receive = handler; },
    postMessage(message) { response = plain(message); }
  }});
  for (const lang of langs) {
    const catalog = plain(toFaqCatalog(readSource(lang), lang));
    receive({data:{type:"INIT",catalog}});
    assert.deepEqual(response,{type:"READY",size:flat(catalog).length});
    let id=0;
    for (const qid of [...catalog.sections.map(s => s.subsections[0].items[0].id), "11-16", "14-09", "12-06"]) {
      const item = utils.findFaqItem(catalog,qid).item;
      const query = qid === "12-06" ? "dyor.io" : item.question;
      const hits = plain(utils.searchFaq(catalog,query));
      if (qid === "12-06") assert.equal(hits.length, 1);
      assert.ok(hits.some(hit=>hit.item.id===qid), lang+" missing search hit "+qid);
      receive({data:{type:"SEARCH",id:++id,query}});
      assert.equal(response.id,id);
      assert.equal(response.type,"RESULTS");
      assert.deepEqual(response.results,hits.slice(0,contract.FAQ_SEARCH_RESULT_LIMIT),lang+" "+qid);
      assert.ok(response.results.some(hit => hit.item.id === qid));
    }
    receive({data:{type:"SEARCH",id:++id,query:""}});
    assert.deepEqual(response.results,[]);
  }
});

test("FAQ page preserves six registered templates and scoped visual geometry", () => {
  const registry = readFileSync(new URL("src/lib/interfaceVariantRegistry.ts", root), "utf8");
  const page = readFileSync(new URL("src/pages/faq.tsx", root), "utf8");
  const tree = readFileSync(new URL("src/components/faq/FaqVerticalTree.tsx", root), "utf8");
  const style = readFileSync(new URL("src/styles/globals.css", root), "utf8");
  assert.match(registry, /FQ: numbered\("FQ", 6\)/);
  assert.match(registry, /"FQ":\{"FQ-06":"FQ-13","FQ-24":"FQ-01"\}/);
  assert.match(page, /variant === "FQ-13" \? "minimal-accordion"/);
  assert.match(page, /className="efhc-faq-page-head"/);
  assert.match(page, /className="efhc-faq-page-index-row"/);
  assert.match(page, /showSectionMetadata=\{false\}/);
  assert.match(tree, /props\.showSectionMetadata !== false/);
  assert.match(style, /\.efhc-faq-shell\[data-public-surface="faq"\]\[data-fq="FQ-04"\] > \.efhc-faq-page-head\s*\{\s*position:sticky/);
  assert.match(style, /\.efhc-faq-shell\[data-public-surface="faq"\]\[data-fq="FQ-05"\] \.efhc-faq-question-node\s*\{\s*border-radius:0/);
});


test("FAQ route distinguishes two-column index and single-column topic focus with one disclosure renderer", () => {
  const page = readFileSync(new URL("src/pages/faq.tsx", root), "utf8");
  const style = readFileSync(new URL("src/styles/globals.css", root), "utf8");
  assert.match(page, /data-faq-index-level=\{props\.level\}/);
  assert.match(page, /level="sections"/);
  assert.match(page, /level="subsections"/);
  assert.equal((page.match(/<FaqPageQuestion key=/g) || []).length, 2);
  assert.match(style, /\[data-fq="FQ-03"\] \.efhc-faq-page-index\[data-faq-index-level="sections"\] \{\s*grid-template-columns: repeat\(2,minmax\(0,1fr\)\)/);
  assert.match(style, /\[data-fq="FQ-04"\] \.efhc-faq-page-index \{\s*grid-template-columns: minmax\(0,1fr\)/);
});


test("FAQ route keeps one material owner and preserves template-specific corner geometry", () => {
  const page = readFileSync(new URL("src/pages/faq.tsx", root), "utf8");
  const style = readFileSync(new URL("src/styles/globals.css", root), "utf8");
  assert.doesNotMatch(page, /<Card className="efhc-faq-page-body"/);
  assert.match(page, /<section className="efhc-faq-page-body"/);
  const block = style.slice(style.indexOf("/* FAQ only: one visible material owner"),style.indexOf("/* USER achievement caption transparency"));
  assert.match(block, /\.efhc-faq-answer-block \{\s*border: 0 !important;\s*border-radius: 0;\s*background: transparent !important/);
  assert.match(block, /\.efhc-faq-section-node \.efhc-faq-question-node \{\s*border-width: 1px 0 0 !important;\s*background: transparent !important/);
  assert.match(block, /\[data-fq="FQ-03"\] \{\s*--faq-index-radius: \.82rem;\s*--faq-question-radius: \.78rem/);
  assert.match(block, /\[data-fq="FQ-05"\] \{\s*--faq-section-radius: \.45rem;\s*--faq-subsection-radius: \.45rem;\s*--faq-question-radius: 0/);
});


test("FAQ transparent material owners outrank shared USER chroma cascade", () => {
  const style = readFileSync(new URL("src/styles/globals.css", root), "utf8");
  const block = style.slice(style.indexOf("/* FAQ only: one visible material owner"),style.indexOf("/* USER achievement caption transparency"));
  const scope = 'html body .efhc-independent-shell[data-interface-app-mode="user"][data-public-shell-route="public"] .efhc-faq-shell[data-public-surface="faq"][data-fq-family="global-theme"][data-fq]';
  for (const selector of ["", " .efhc-faq-answer-block", " .efhc-faq-subsection-node", " .efhc-faq-section-node .efhc-faq-question-node"]) {
    assert.ok(block.includes(scope + selector + " {"), "FAQ cascade lost route scope: " + selector);
  }
  assert.ok(block.includes("background: transparent !important"));
  assert.ok(block.includes(scope + " .efhc-faq-search-control:has(input:focus) > div:first-child {"));
  assert.ok(block.includes(scope + " .efhc-faq-search-control:not(:has(input:focus)) > div:first-child {"));
  assert.match(block, /\.efhc-faq-search-control input \{[^}]*outline-style: none !important;/);
  assert.match(block, /\.efhc-faq-search-control input::-webkit-search-cancel-button \{\s*appearance: none;/);
  assert.match(block, /\.efhc-faq-search-control button \{\s*min-width: 2rem !important;\s*min-height: 2\.75rem !important;/);
  assert.match(block, /\.efhc-faq-question-node > summary \{\s*justify-content: flex-start !important;/);
  assert.match(block, /\.efhc-faq-question-node \{\s*border-radius: var\(--faq-question-radius\) !important;/);
  assert.match(block, /\[data-fq="FQ-02"\] \.efhc-faq-section-node > summary \{\s*min-height: var\(--faq-section-height\) !important;/);
});

test("FAQ disclosure regression: transparent open headers, physical FQ-13 and card-owned search gap", () => {
  const style = readFileSync(new URL("src/styles/globals.css", root), "utf8");
  const registry = readFileSync(new URL("src/lib/interfaceVariantRegistry.ts", root), "utf8");
  assert.match(registry, /"FQ":\{"FQ-06":"FQ-13","FQ-24":"FQ-01"\}/);
  const block = style.slice(style.indexOf("/* FAQ disclosure regression:"), style.indexOf("/* USER achievement caption transparency"));
  assert.match(block, /\[open\] > summary \{\s*background: transparent !important;/);
  assert.match(block, /\[data-fq="FQ-13"\]\)\s*:is\(\.efhc-faq-section-node,\.efhc-faq-subsection-node\)\[open\][^{]*\{\s*padding-block-start: 8px !important;/);
  assert.match(block, /> \.efhc-faq-page-head \{\s*display: grid !important;\s*grid-template-columns: minmax\(0, 1fr\);\s*row-gap: 12px !important;/);
  assert.match(block, /> \.efhc-faq-user-header \{\s*padding-block-end: 0 !important;/);
  assert.match(block, /> \.efhc-faq-search-zone \{\s*padding-block-start: 0 !important;/);
  assert.doesNotMatch(style, /:is\(\.efhc-faq-section-node, \.efhc-faq-subsection-node, \.efhc-faq-question-node\)\[open\] > summary,/);
});


test("OWNER-approved justification applies only to public FAQ answer paragraphs and list items", () => {
  const style = readFileSync(new URL("src/styles/globals.css", root), "utf8");
  const marker = "/* OWNER 10.12.2026: justify FAQ answers only; preserve accepted questions and geometry. */";
  assert.equal(style.split(marker).length, 2);
  const block = style.split(marker)[1].split("/* USER achievement caption transparency")[0];
  assert.match(block, /#efhc-main-content\s+\.efhc-faq-shell\[data-public-surface="faq"\]\[data-fq-family="global-theme"\]\[data-fq\]\s+\.efhc-faq-answer-content :is\(p,li\)\s*\{\s*text-align: justify !important;\s*text-align-last: start;\s*overflow-wrap: anywhere;\s*\}/);
  assert.doesNotMatch(block, /summary|background|border|padding|margin|font-size/);
});

test("Wallet references in FAQ match the shared header and profile label", () => {
  const references = [
    "02-01", "03-01", "03-09", "04-03", "04-04", "04-06",
    "04-07", "04-08", "04-10", "09-01", "09-02", "13-04",
  ];
  for (const lang of langs) {
    const locale = readUi(lang);
    const label = locale["wallet.title"];
    assert.ok(label?.trim(), lang);
    const answers = new Map(readSource(lang).sections.flatMap(section =>
      section.items.map(item => [item.id, item.answer])));
    for (const id of references) {
      assert.ok(answers.get(id)?.includes(label), lang + " " + id + " expected " + label);
    }
  }
});

test("FAQ quotes the compact wallet controls verbatim across all locales", () => {
  for (const lang of langs) {
    const locale = readUi(lang);
    const answers = new Map(readSource(lang).sections.flatMap(section =>
      section.items.map(item => [item.id, item.answer])));
    for (const [id, keys] of [
      ["04-03", ["linked_wallets", "make_primary", "primary_badge"]],
      ["04-04", ["linked_wallets", "remove"]],
      ["04-07", ["linked_wallets", "connect_button"]],
      ["04-08", ["linked_wallets"]],
    ]) {
      const [open, close] = ({
        da: "»«", de: "„“", en: "“”", nl: "“”", hi: "‘’", ja: "「」", ko: "‘’", "pt-BR": "“”", pl: "„”",
      })[lang] || "«»";
      for (const key of keys) {
        const label = locale["wallet." + key];
        assert.ok(label?.trim() && answers.get(id).split(open).slice(1).some(part => part.split(close)[0].trim() === label), lang + " " + id + " " + key);
      }
    }
  }
});

test("FAQ price answer displays a named DYOR link in all languages", () => {
  const react = {Fragment: Symbol("fragment"), createElement(type, props, ...children) {
    return {type, props, children};
  }};
  const {FaqAnswerText} = load("src/components/faq/FaqAnswerText.tsx", {react:{default:react}});
  const links = node => Array.isArray(node) ? node.flatMap(links)
    : !node || typeof node !== "object" ? []
    : node.type === "a" ? [node] : links(node.children);
  for (const lang of langs) {
    const href = lang === "ru" ? "https://dyor.io/ru/token/EQDNcpWf9mXgSPDubDCzvuaX-juL4p8MuUwrQC-36sARRBuw" : "https://dyor.io/token/EQDNcpWf9mXgSPDubDCzvuaX-juL4p8MuUwrQC-36sARRBuw";
    const item = readSource(lang).sections.flatMap(section => section.items).find(answer => answer.id === "12-06");
    const [link, extra] = links(FaqAnswerText({text:item.answer}));
    assert.equal(extra, undefined, lang);
    assert.deepEqual(plain(link.children), ["DYOR"], lang);
    assert.equal(link.props.href, href, lang);
    assert.equal(link.props.className, "efhc-faq-dyor-link", lang);
    assert.equal(link.props.rel, "noopener noreferrer", lang);
  }
  const [bare] = links(FaqAnswerText({text:"See https://example.com/path."}));
  assert.deepEqual(plain(bare.children), ["https://example.com/path"]);
});

test("both approved level tables keep all numbers and tiers in every language", () => {
  const energy = [0, 100, 300, 600, 1000, 2000, 3500, 5000, 7500, 10000, 15000, 20000];
  const referrals = [0, 10, 100, 1000, 3000, 10000];
  const prizes = [1, 10, 100, 300, 1000];
  const numbers = text => Number(text.replace(/\D/g, ""));
  for (const lang of langs) {
    const items = readSource(lang).sections.flatMap(section => section.items);
    for (const [id, thresholds] of [["14-09", energy], ["11-16", referrals]]) {
      const table = items.find(item => item.id === id).answer.split("\n").filter(line => line.startsWith("|"));
      assert.equal(table.length, thresholds.length + 2, lang+" "+id);
      const columns = table.map(line => line.trim().slice(1,-1).split("|").map(cell => cell.trim()));
      assert.ok(columns.every(row => row.length === 3), lang+" "+id+" exactly three columns");
      const rows = columns.slice(2);
      assert.deepEqual(rows.map(row => numbers(row[id === "14-09" ? 2 : 1])), thresholds, lang+" "+id);
      assert.deepEqual(rows.map(row => numbers(row[0])), thresholds.map((_, i) => i + (id === "14-09" ? 1 : 0)));
      if (id === "11-16") {
        assert.match(columns[0][2], /EFHCb/);
        assert.doesNotMatch(rows[0][2], /\d/);
        assert.deepEqual(rows.slice(1).map(row => numbers(row[2])), prizes, lang);
      }
    }
  }
});

test("FAQ lists the 22 picker options and preserves fixed navigation and token names", () => {
  const entries = lang => new Map(readSource(lang).sections.flatMap(section =>
    section.items.map(item => [item.id, item])));
  const ru = entries("ru");
  const terms = ["Energy for Humanity Coin", "EFHC VIP NFT", "EFHCm", "EFHCb", "EFHCj",
    "GRAM", "TON", "USDT", "Activ", "VIP", "MAX", "PNL", "kWh", "MWh", "Global ID"];
  const flags = "🇺🇸 🇩🇰 🇳🇱 🇵🇭 🇫🇷 🇩🇪 🇮🇳 🇮🇩 🇮🇹 🇯🇵 🇰🇷 🇲🇾 🇵🇱 🇵🇹 🇧🇷 🇷🇺 🇪🇸 🇰🇪 🇹🇭 🇹🇷 🇺🇦 🇻🇳".split(" ");
  for (const lang of langs) {
    const items = entries(lang);
    const answer = id => items.get(id).answer;
    const options = answer("15-01").split("\n").filter(row => row.startsWith("- "));
    assert.equal(options.length, langs.length, lang);
    assert.ok(answer("15-01").includes(String(options.length)), lang);
    assert.deepEqual(options.map(row => row.split(" ")[1]), flags, lang);
    for (const [id, labels] of Object.entries({
      "03-09": ["Energy", "Panels", "Exchange", "Tasks", "Referrals", "Ranks"],
      "06-16": ["Panels"], "08-07": ["Exchange"], "09-03": ["Exchange"],
      "12-01": ["HUB", "Shop"], "12-06": ["HUB", "Shop"], "13-02": ["HUB", "Shop"],
    })) {
      for (const label of labels) assert.ok(answer(id).includes(label), lang + " " + id + " " + label);
    }
    for (const [id, reference] of ru) {
      const item = items.get(id);
      const text = item.question + " " + item.answer;
      for (const term of terms) {
        if (reference.question.includes(term) || reference.answer.includes(term)) {
          assert.ok(text.includes(term), lang + " " + id + " " + term);
        }
      }
    }
    const ui = readUi(lang);
    for (const [id, key] of [
      ["06-16", "panels.buy_panel"], ["08-07", "exchange.action_exchange_kwh"],
      ["09-03", "withdraw.create_request"], ["09-08", "withdraw.cancel_request"],
      ["10-03", "tasks.action_execute"], ["11-09", "referrals.copy_link"],
      ["12-05", "portal.browser_shop.nav_orders"], ["14-05", "ranks.find_me"], ["15-02", "hub.action_admin"],
    ]) assert.ok(answer(id).includes(ui[key]), lang + " " + id + " " + key);
  }
});
