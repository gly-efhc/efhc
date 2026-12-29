import { compileTestSource, runTestCommonJs } from "../helpers/test-compiler.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import vm from "node:vm";

const root = new URL("../../../frontend/", import.meta.url);
const source = readFileSync(new URL("src/lib/tasks/templates.ts", root), "utf8");
const outputText = compileTestSource(source);
const api = runTestCommonJs(outputText, {});
const base = [
  ["demo_join_telegram", "join_channel", "telegram_join"],
  ["demo_watch_builtin", "watch_ad", "rewarded_ad"],
  ["demo_website_visit", "visit", "website_visit"],
  ["demo_partner_webapp", "partner_webapp", "partner_webapp"],
  ["demo_partner_bot", "partner_bot", "partner_bot"],
];

test("the original catalog and editor records resolve to the same five translated actions", () => {
  assert.equal(api.TASK_TEMPLATES.length, base.length);
  const dir = new URL("public/locale/", root);
  const files = readdirSync(dir).filter(name => name.endsWith(".json"));
  assert.equal(files.length, 21);
  for (const file of files) {
    const dict = JSON.parse(readFileSync(new URL(file, dir), "utf8"));
    const labels = new Set();
    for (const [code, kind, id] of base) {
      const template = api.publicTaskTemplate({ code, kind, is_active: true });
      assert.equal(template.id, id);
      assert.equal(api.publicTaskTemplate({ code: kind + "_new", kind, is_active: true,
        meta: { template: { id } } }), template);
      const label = dict[template.titleKey];
      assert.ok(label?.trim() && label !== template.titleKey, file + " " + id);
      labels.add(label);
    }
    assert.equal(labels.size, base.length, file);
  }
});

test("unknown, inactive, ambiguous and mismatched records cannot use a base title", () => {
  const visit = { code: "demo_website_visit", kind: "visit", is_active: true };
  for (const change of [
    {code: "other"}, {kind: "custom"}, {kind: null}, {kind: "partner_bot"},
    {is_active: false}, {meta: {template: {id: "obsolete"}}},
    {meta: {template: {id: "telegram_join"}}}, {meta: {template: {}}},
  ]) assert.equal(api.publicTaskTemplate({...visit, ...change}), null);
});

test("Russian membership task audience follows selected app language alone", () => {
  const item = { code: "efhc_group_ru", kind: "join_channel", is_active: true,
    meta: { template: { id: "telegram_join" }, audience_language: "ru" } };
  assert.ok(api.publicTaskTemplate(item));
  assert.equal(api.taskVisibleForLanguage(item, "ru"), true);
  for (const language of ["uk", "en", "", "unknown", "RU"]) {
    assert.equal(api.taskVisibleForLanguage(item, language), false);
  }
  assert.equal(api.taskVisibleForLanguage({...item, meta: {...item.meta, audience_language: null}}, "en"), true);
  assert.equal(api.taskVisibleForLanguage({...item, kind: "watch_ad"}, "en"), true);
});
