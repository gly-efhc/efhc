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
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022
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
const langs = ["ru","en","uk","de","fr","es","it","tr","pl","da","hi","id","sw","pt","ko","ja"];
const flat = c => c.sections.flatMap(s => s.subsections.flatMap(ss => ss.items));
const fallback = plain(load("src/data/faq/catalogs.ts").faqCatalogByLang);
const contract = load("src/data/faq/searchContract.ts");
const utils = load("src/data/faq/utils.ts", {"./searchContract": contract});
const changed = ["7-2","10-11","8-11","7-18","12-15","15-6","11-9","10-2","6-11","1-8","1-9","2-3","3-4","9-6","20-2"];
const deleted = ["13-8","3-1","4-1","4-11","5-8","7-13","11-7","13-4","13-7","14-2","14-17","16-1","16-8","17-5","18-2","19-4","19-24"];
test("Approved FAQ catalogs: all 16 languages, 20 sections, 200 Q&A and exact fallback parity", () => {
  let ids;
  assert.deepEqual(Object.keys(fallback).sort(), [...langs].sort());
  for (const lang of langs) {
    const catalog = JSON.parse(readFileSync(new URL("public/faq/" + lang + ".json", root), "utf8"));
    assert.deepEqual(catalog, fallback[lang], lang + " static/fallback mismatch");
    assert.deepEqual(plain(utils.faqCounts(catalog)), {sections:20,subsections:20,items:200});
    const items = flat(catalog);
    const current = items.map(i => i.id);
    assert.equal(new Set(current).size,200);
    if (ids) assert.deepEqual(current,ids,lang+" order");
    ids = current;
    assert.equal(catalog.sections.find(s => s.id === "13").title, "Hub");
    for (const id of deleted) assert.equal(utils.findFaqItem(catalog,id),null,lang+" removed "+id);
    assert.ok(utils.findFaqItem(catalog,"10-7"),lang+" retained withdrawal cancellation FAQ");
    const total = utils.findFaqItem(catalog,"3-4").item.answer;
    assert.ok(total.includes("EFHCm") && total.includes("EFHCb"),lang+" main and bonus labels");
    assert.ok(utils.findFaqItem(catalog,"9-6").item.answer.includes("10 EFHCm"),lang+" withdrawal minimum");
    const activation = utils.findFaqItem(catalog,"7-2").item.answer;
    assert.ok(activation.includes("kWh") && activation.includes("Activ") && !activation.includes("EFHCm"),lang+" activation semantics");
    for (const id of changed) assert.ok(utils.findFaqItem(catalog,id),lang+" "+id);
    for (let n=6;n<=23;n++) assert.ok(utils.findFaqItem(catalog,"19-"+n),lang+" protected level");
    for (const item of items) assert.ok(item.question.trim() && item.answer.trim(), lang+" "+item.id);
  }
});
test("Actual FAQ search worker and synchronous search agree in all 16 languages", () => {
  let receive, response;
  load("src/workers/faqSearch.worker.ts", {"../data/faq/searchContract": contract}, {self:{
    addEventListener(type, handler) { assert.equal(type,"message"); receive = handler; },
    postMessage(message) { response = plain(message); }
  }});
  for (const lang of langs) {
    const catalog = fallback[lang];
    receive({data:{type:"INIT",catalog}});
    assert.deepEqual(response,{type:"READY",size:200});
    let id=0;
    for (const qid of changed) {
      const item = utils.findFaqItem(catalog,qid).item;
      const query = item.question;
      const hits = plain(utils.searchFaq(catalog,query));
      assert.ok(hits.some(hit=>hit.item.id===qid), lang+" missing search hit "+qid);
      receive({data:{type:"SEARCH",id:++id,query}});
      assert.equal(response.id,id);
      assert.equal(response.type,"RESULTS");
      assert.deepEqual(response.results,hits.slice(0,contract.FAQ_SEARCH_RESULT_LIMIT),lang+" "+qid);
      assert.ok(response.results.every(hit=>!deleted.includes(hit.item.id)));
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
  assert.match(registry, /"FQ":\{"FQ-06":"FQ-13"\}/);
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
  assert.match(registry, /"FQ":\{"FQ-06":"FQ-13"\}/);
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
