import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import {createRequire} from "node:module";
import vm from "node:vm";
const source=readFileSync(new URL("../../../frontend/src/pages/admin/users.tsx",import.meta.url),"utf8");
const css=readFileSync(new URL("../../../frontend/src/styles/admin-user-tabs.module.css",import.meta.url),"utf8");
test("Admin selected user has all four canonical profile destinations in a single row",()=>{
 assert.match(source,/\[\["profile","Профиль"\],\["funds","Средства"\],\["history","Баланс"\],\["providers","Провайдеры"\]\]/);
 assert.match(source,/data-admin-user-tab=\{tab\} data-active=\{activeTab===tab\} onClick=\{\(\)=>setTab\(tab\)\}/);
 assert.match(source,/if \(selected\?\.global_id\) query.global_id = String\(selected.global_id\)/);
 assert.match(css,/grid-template-columns: repeat\(4, minmax\(0, 1fr\)\)/);
 assert.match(css,/\.tab\[data-active="true"\]/);
});

test("Admin exact provider lookup is available before user selection and requires live access",()=>{
 assert.match(source,/ADMIN_USERS_RESOLVE_PROVIDER_PATH\}\?\$\{query\.toString\(\)\}`,\s*"GET",\s*\{\},\s*"live",/);
 assert.match(source,/value=\{providerSubject\}\s*maxLength=\{512\}\s*disabled=\{providerLoading\}/);
 assert.match(source,/disabled=\{!providerSubject\.trim\(\) \|\| providerLoading\}/);
 assert.match(source,/function resetUserSelection\(\) \{[\s\S]*?setProviderSubject\(""\)/);
});

test("Recent Global IDs persist per live Admin and only open protected user lookups",()=>{
 assert.match(source,/auth\.status === "authenticated" \? auth\.context\?\.global_id/);
 assert.match(source,/useSyncExternalStore\(subscribeAdminView, \(\) => cachedAdminView\(adminOwner\)/);
 assert.match(source,/const recentOwner = access === "allowed" \? adminOwner : null/);
 assert.match(source,/key=\{adminOwner \?\? "unbound"\}/);
 assert.match(source,/storageKey: `\$\{ADMIN_USERS_LAST_GLOBAL_ID_KEY\}:\$\{adminOwner/);
 assert.match(source,/data\.global_id !== requestedId[\s\S]*?if \(readMode === "live"\) rememberUser\(data\.global_id, session\)/);
 assert.match(source,/cachedAdminView\(adminOwner\) !== "allowed" \|\| !isAdminSessionCurrent\(session\)/);
 assert.match(source,/const restore = \(\) => \{\s*if \(cachedAdminView\(recentOwner\) === "allowed"\) setRecentIds\(readRecentAdminUsers\(recentOwner\)\);\s*\};[\s\S]*?\}, \[recentOwner\]\);/);
 assert.match(source,/\{recentOwner \? \([\s\S]*?data-admin-recent-users="true"[\s\S]*?onClick=\{\(\) => selectRecentUser\(id\)\}/);
 assert.match(source,/function selectRecentUser\(id: GlobalId\) \{[\s\S]*?void loadUser\(id, activeTab, "live"\);/);
 const reset=source.slice(source.indexOf("function resetUserSelection()"),source.indexOf("const balances ="));
 assert.ok(reset.includes("clearGlobalId()"));
 assert.doesNotMatch(reset,/recentIds|setRecent|readRecent|rememberRecent|localStorage/);
});

test("Recent Global IDs retain three distinct canonical strings across sessions and isolate administrators",()=>{
 const require=createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json",import.meta.url));
 const ts=require("typescript");
 const vmContext=vm.createContext({});
 const files=new Map();
 const root=new URL("../../../frontend/src/",import.meta.url);
 function load(relativePath) {
  if(files.has(relativePath))return files.get(relativePath).exports;
  const module={exports:{}};
  files.set(relativePath,module);
  const js=ts.transpileModule(readFileSync(new URL(relativePath,root),"utf8"),{compilerOptions:{
   target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,
  }}).outputText;
  vm.runInContext("(function(require,module,exports){"+js+"\n})",vmContext)(
   name=>{
    if(name==="../types/identity")return load("types/identity.ts");
    if(name==="./adminRecentUsers")return load("lib/adminRecentUsers.ts");
    if(name==="./auth-session")return {AUTH_SESSION_STORAGE_KEY:"EFHC_AUTH"};
    if(name==="../demo/session")return {GUEST_RESUME_STORAGE_KEY:"EFHC_GUEST",DEMO_SCOPE_STORAGE_KEY:"EFHC_DEMO"};
    // No unrelated cleanup or navigation is invoked by clearEfHcResetStorage.
    if(["./appBasePath","./clearDownloadedDisplaySnapshots","./userDataCache","./displayOwner","./settings"].includes(name))return {};
    throw Error("Unexpected import: "+name);
   },module,module.exports);
  return module.exports;
 }
 const data=new Map();
 const storage={get length(){return data.size;},key:i=>[...data.keys()][i]??null,getItem:key=>data.get(key)??null,setItem:(key,value)=>data.set(key,value),removeItem:key=>data.delete(key)};
 const owner="0000003001", other="0000003002";
 const a="0000000101", b="0000000102", c="0000000103", d="0000000104";
 const prefs=load("lib/adminRecentUsers.ts");
 for(const id of [a,b,c,b,d]) prefs.rememberRecentAdminUser(owner,id,[],storage);
 assert.deepEqual(Array.from(prefs.readRecentAdminUsers(owner,storage)),[d,b,c]);
 assert.deepEqual(Array.from(prefs.readRecentAdminUsers(other,storage)),[]);
 prefs.rememberRecentAdminUser(other,a,[],storage);
 assert.deepEqual(Array.from(prefs.readRecentAdminUsers(other,storage)),[a]);
 // Exercise the actual explicit application reset: no protected detail snapshot retained.
 storage.setItem("efhc:admin:users:last-global-id:"+owner,d);
 const cacheSource=readFileSync(new URL("../../../frontend/src/lib/adminReadCache.ts",import.meta.url),"utf8");
 const cacheKey=cacheSource.match(/const KEY = "([^"]+)"/)?.[1];
 assert.ok(cacheKey);
 storage.setItem(cacheKey+":"+owner,"snapshot");
 const session={length:0,key:()=>null};
 load("lib/fullPwaReset.ts").clearEfHcResetStorage(storage,session,owner);
 assert.equal(storage.getItem("efhc:admin:users:last-global-id:"+owner),null);
 assert.equal(storage.getItem(cacheKey+":"+owner),null);
 assert.deepEqual(Array.from(prefs.readRecentAdminUsers(owner,storage)),[d,b,c]);
 assert.deepEqual(Array.from(prefs.readRecentAdminUsers(other,storage)),[a]);
 files.clear(); // a new module instance reads only persistent navigation IDs
 assert.deepEqual(Array.from(load("lib/adminRecentUsers.ts").readRecentAdminUsers(owner,storage)),[d,b,c]);
 storage.setItem(prefs.adminRecentUsersKey(owner), JSON.stringify([a,a,101,"0000000000","short",b,c,d]));
 assert.deepEqual(Array.from(prefs.readRecentAdminUsers(owner,storage)),[a,b,c]);
 assert.deepEqual(Array.from(prefs.rememberRecentAdminUser(owner,d,[b,c],null)),[d,b,c]);
 assert.deepEqual(Array.from(prefs.rememberRecentAdminUser(owner,"0000000000",[],storage)),[]);
});

// Same addressed Admin profile contract: preserve name and render only the returned public handles.
test("Admin selected profile name and verified public social handle table are separate",()=>{
 const dashboard=readFileSync(new URL("../../../frontend/src/components/admin/AdminUsersDashboardRuntime.tsx",import.meta.url),"utf8");
 const presentation=readFileSync(new URL("../../../frontend/src/styles/admin-users-presentation.css",import.meta.url),"utf8");
 assert.doesNotMatch(source,/return name \? `@\$\{name\}`/);
 assert.doesNotMatch(dashboard,/return username \? `@\$\{username\}`/);
 assert.match(presentation,/\.efhc-admin-user-profile[^{}]*\.efhc-profile-name[^{]*\{[^}]*text-align:\s*left/);
 assert.match(presentation,/\.efhc-admin-user-profile[^{}]*\.efhc-profile-name-row\s*\{[^}]*width:100%;[^}]*justify-self:stretch !important;[^}]*justify-content:flex-start !important/);
 assert.match(source,/data-admin-social-handles="true"/);
 assert.match(source,/social_handles/);
 assert.match(source,/publicSocialHandles\.length > 0/);
 assert.match(source,/Сгенерировано · kWh<\/span>/);
 assert.match(source,/Доступно · kWh<\/span>/);
 const stats=source.slice(source.indexOf('data-admin-user-profile-stats="true"'),source.indexOf('Данные профиля'));
 assert.doesNotMatch(stats,/<small>kWh<\/small>/);
});
