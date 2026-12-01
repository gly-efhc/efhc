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
const changed = ["10-11","8-11","7-18","12-15","15-6","11-9","10-2","6-11"];
test("Approved FAQ catalogs: all 16 languages, 20 sections, 214 Q&A and exact fallback parity", () => {
  let ids;
  assert.deepEqual(Object.keys(fallback).sort(), [...langs].sort());
  for (const lang of langs) {
    const catalog = JSON.parse(readFileSync(new URL("public/faq/" + lang + ".json", root), "utf8"));
    assert.deepEqual(catalog, fallback[lang], lang + " static/fallback mismatch");
    assert.deepEqual(plain(utils.faqCounts(catalog)), {sections:20,subsections:20,items:214});
    const items = flat(catalog);
    const current = items.map(i => i.id);
    assert.equal(new Set(current).size,214);
    if (ids) assert.deepEqual(current,ids,lang+" order");
    ids = current;
    assert.equal(catalog.sections.find(s => s.id === "13").title, "Hub");
    assert.equal(utils.findFaqItem(catalog,"13-8"),null);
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
    assert.deepEqual(response,{type:"READY",size:214});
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
      assert.ok(response.results.every(hit=>hit.item.id!=="13-8"));
    }
    receive({data:{type:"SEARCH",id:++id,query:""}});
    assert.deepEqual(response.results,[]);
  }
});
