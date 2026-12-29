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

test("Telegram audiences support all 22 server languages, explicit all, multiple, and Portugal/Brazil", () => {
  const options = Array.from(api.TASK_AUDIENCE_LANGUAGES, ([value]) => value);
  const schema = readFileSync(new URL("../../../backend/app/schemas/notification_preferences_schemas.py", import.meta.url), "utf8");
  const languages = [...schema.match(/NotificationLanguage = Literal\[([\s\S]*?)\]/)[1].matchAll(/"([^"]+)"/g)].map(match => match[1]);
  assert.equal(options.length, 22);
  assert.deepEqual([...options].sort(), languages.sort());
  const item = {kind:"join_channel", meta:{audience_languages:["ru","pt-BR","vi"]}};
  for (const lang of options) assert.equal(api.taskVisibleForLanguage(item,lang), ["ru","pt-BR","vi"].includes(lang), lang);
  for (const lang of options) {
    assert.equal(api.taskVisibleForLanguage({kind:"join_channel",meta:{audience_languages:[lang]}},lang),true);
    assert.equal(api.taskVisibleForLanguage({kind:"join_channel",meta:{audience_languages:[]}},lang),true);
  }
  assert.equal(api.taskAudienceLanguage("pt","pt-BR"),"pt-BR");
  assert.equal(api.taskAudienceLanguage("pt","pt-PT"),"pt");
  assert.equal(api.taskVisibleForLanguage(item,api.taskAudienceLanguage("pt","pt-PT")),false);
  assert.equal(api.taskVisibleForLanguage(item,api.taskAudienceLanguage("pt","pt-BR")),true);
  for (const meta of [{audience_languages:["ru","fake"]},{audience_languages:["ru","ru"]},
      {audience_languages:null},{audience_languages:"ru"},{audience_languages:[],audience_language:"ru"}]) {
    assert.equal(api.taskVisibleForLanguage({kind:"join_channel",meta},"ru"),false);
  }
  const dir = new URL("public/locale/", root);
  for (const file of readdirSync(dir).filter(name=>name.endsWith(".json"))) {
    const dict=JSON.parse(readFileSync(new URL(file,dir),"utf8"));
    for (const key of ["tasks.telegram_completed","tasks.telegram_identity_required"]) assert.ok(dict[key]?.trim(), file+" "+key);
  }
  const brazil = JSON.parse(readFileSync(new URL("src/lib/portuguese-brazil.json",root),"utf8"));
  assert.ok(brazil["tasks.telegram_completed"] && brazil["tasks.telegram_identity_required"]);
});

test("A Telegram membership return consumes only one request after departure, never on owner switch", () => {
  const pendingApi = runTestCommonJs(compileTestSource(readFileSync(new URL("src/lib/tasks/telegramMembershipReturn.ts",root),"utf8")), {URL});
  const flow = pendingApi.createMembershipReturn();
  flow.arm("owner","task");
  assert.equal(flow.take("owner",true),null);
  flow.depart();
  assert.equal(flow.take("owner",false),null);
  assert.equal(flow.take("owner",true).taskId,"task");
  assert.equal(flow.take("owner",true),null);
  flow.arm("owner","task2"); flow.depart();
  assert.equal(flow.take("other",true),null);
  assert.equal(flow.take("owner",true),null);
  flow.arm("owner","task3");
  assert.equal(flow.matches("owner","task3"),true);
  assert.equal(flow.matches("other","task3"),false);
  flow.clear();
  assert.equal(flow.matches("owner","task3"),false);
  assert.equal(pendingApi.membershipTargetUrl("@EnergyForHumanity"),"https://t.me/EnergyForHumanity");
  assert.equal(pendingApi.membershipTargetUrl("https://t.me/EnergyForHumanity"),"https://t.me/EnergyForHumanity");
  assert.equal(pendingApi.membershipTargetUrl("https://t.me.example.com/group"),null);
  const page=readFileSync(new URL("src/pages/tasks.tsx", root),"utf8");
  assert.doesNotMatch(page,/data-task-action="verify-membership"/);
  assert.match(page,/membershipReturn\.current\.arm\(globalId, item\.id\)/);
  assert.match(page,/membershipReturn\.current\.take\(currentOwner\.current, foreground\)/);
  assert.match(page,/confirmedMembership\.taskIds\.has\(item\.id\)/);
});

test("A one-time website redirect uses only the issued opaque ticket, consumed on one returned focus", () => {
  const api=runTestCommonJs(compileTestSource(readFileSync(new URL("src/lib/tasks/telegramMembershipReturn.ts",root),"utf8")), {URL});
  const now=Date.parse("2026-12-29T09:00:00Z"), ticket="signed.valid.attempt";
  assert.equal(api.readWebsiteVisitAttempt({website_visit:{ticket,expires_at:"2026-12-29T09:15:00Z"}},now),ticket);
  assert.equal(api.readWebsiteVisitAttempt({website_visit:{ticket,expires_at:"2026-12-29T08:59:00Z"}},now),null);
  assert.equal(api.readWebsiteVisitAttempt({website_visit:{ticket:"https://attacker.example",expires_at:"2026-12-29T09:15:00Z"}},now),null);
  const url=new URL(api.websiteVisitOpenUrl("https://backend.example",ticket));
  assert.equal(url.origin,"https://backend.example");
  assert.equal(url.pathname,"/api/tasks/visit/open");
  assert.equal(url.search,"");
  assert.equal(url.hash,"#"+ticket);
  const flow=api.createMembershipReturn();
  flow.arm("owner","visit",ticket);
  assert.equal(flow.take("owner",true),null);
  flow.depart();
  assert.equal(flow.take("owner",true).ticket,ticket);
  assert.equal(flow.take("owner",true),null);
  flow.arm("owner","visit",ticket);
  assert.equal(flow.takeExplicit("foreign","visit"),null);
  assert.equal(flow.takeExplicit("owner","visit").ticket,ticket);
  assert.equal(flow.takeExplicit("owner","visit"),null);
  const page=readFileSync(new URL("src/pages/tasks.tsx",root),"utf8");
  assert.match(page,/membershipReturn\.current\.arm\(owner, item\.id, ticket\)/);
  assert.match(page,/websiteVisitOpenUrl\(origin, ticket\)/);
  assert.match(page,/void claim\(item, ticket\)/);
  assert.match(page,/confirmedMembership\.taskIds\.has\(item\.id\)/);
});


test("All partner launches preserve configured origin and action; actual ad guard rejects duplicate and stale owners", () => {
  const helper=runTestCommonJs(compileTestSource(readFileSync(new URL("src/lib/tasks/telegramMembershipReturn.ts",root),"utf8")), {URL, URLSearchParams});
  const attempt="a123_"+"Z".repeat(43);
  for (const [kind,target,parameter] of [
    ["partner_webapp","https://example.org/app?q=1","efhc_attempt"],
    ["partner_webapp","https://t.me/fixture_bot/app","startapp"],
    ["partner_bot","https://t.me/fixture_bot","start"],
  ]) {
    const launch=new URL(target);
    launch.searchParams.set(parameter,attempt);
    assert.equal(helper.partnerLaunchTarget(target,launch.toString(),kind).searchParams.get(parameter),attempt);
    assert.throws(()=>helper.partnerLaunchTarget(target,"https://evil.example/app?"+parameter+"="+attempt,kind));
    launch.searchParams.set("forged","true");
    assert.throws(()=>helper.partnerLaunchTarget(target,launch.toString(),kind));
  }
  const guard=helper.createOwnerTaskRun();
  const first=guard.start("owner-1","adsgram-task");
  assert.ok(first);
  assert.equal(guard.start("owner-1","adsgram-task"),null);
  assert.equal(guard.start("owner-1","different-task"),null);
  const next=guard.start("owner-2","adsgram-task");
  assert.ok(next && guard.isCurrent(next,"owner-2"));
  assert.equal(guard.isCurrent(first,"owner-2"),false);
  guard.finish(first);
  assert.equal(guard.isCurrent(next,"owner-2"),true);
  guard.finish(next);
  assert.ok(guard.start("owner-2","adsgram-task"));
  const page=readFileSync(new URL("src/pages/tasks.tsx",root),"utf8");
  assert.match(page,/await startPartnerTask\(item\.id\)/);
  assert.match(page,/if \(isPartnerTask\(item\)\) \{ void refreshPartnerConfirmation\(item\)/);
  assert.match(page,/markMembershipCompleted\(owner, item\.id\)/);
  assert.match(page,/adRun\.current\.start\(owner, item\.code\)/);
});
