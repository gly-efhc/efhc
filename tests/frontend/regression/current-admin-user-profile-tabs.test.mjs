import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
const source=readFileSync(new URL("../../../frontend/src/pages/admin/users.tsx",import.meta.url),"utf8");
const css=readFileSync(new URL("../../../frontend/src/styles/admin-user-tabs.module.css",import.meta.url),"utf8");
test("Admin selected user has all four canonical profile destinations in a single row",()=>{
 assert.match(source,/\[\["profile","Профиль"\],\["funds","Средства"\],\["history","Баланс"\],\["providers","Провайдеры"\]\]/);
 assert.match(source,/data-admin-user-tab=\{tab\} data-active=\{activeTab===tab\} onClick=\{\(\)=>setTab\(tab\)\}/);
 assert.match(source,/if \(selected\?\.global_id\) query.global_id = String\(selected.global_id\)/);
 assert.match(css,/grid-template-columns: repeat\(4, minmax\(0, 1fr\)\)/);
 assert.match(css,/\.tab\[data-active="true"\]/);
 assert.match(source,/\{activeTab === "funds" \? \([\s\S]*?value=\{balances \? formatD8ToHuman\(balances\.total\) : "—"\}/);
});

test("Admin exact provider lookup is available before user selection and requires live access",()=>{
 assert.doesNotMatch(source,/\{selected \? \(\s*<div className=\{userTabsStyles\.tabs\}/);
 assert.doesNotMatch(source,/!selected && activeTab !== "providers" \? \([\s\S]*?setTab\("providers"\)/);
 assert.match(source,/ADMIN_USERS_RESOLVE_PROVIDER_PATH\}\?\$\{query\.toString\(\)\}`,\s*"GET",\s*\{\},\s*"live",/);
 assert.match(source,/value=\{providerSubject\}\s*maxLength=\{512\}\s*disabled=\{providerLoading\}/);
 assert.match(source,/disabled=\{!providerSubject\.trim\(\) \|\| providerLoading\}/);
 assert.match(source,/function resetUserSelection\(\) \{[\s\S]*?setProviderSubject\(""\)/);
});
