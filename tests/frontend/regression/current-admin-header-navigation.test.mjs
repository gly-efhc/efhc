import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
const read=p=>readFileSync(new URL("../../../frontend/src/"+p,import.meta.url),"utf8");
test("authorized Admin has USER, payout wallet, Menu, HUB without duplicate controls; USER keeps four existing actions",()=>{
 const h=read("components/GlobalHeader.tsx");
 assert.match(h,/data-action-count="4"/);
 const branches=h.split("{props.adminNavigation ? <>")[1].split("</>}")[0];
 const [admin,user]=branches.split("</> : <>");
 assert.deepEqual([...admin.matchAll(/data-action="([^"]+)"/g)].map(m=>m[1]),["AdminUser","AdminWallet","AdminMenu"]);
 assert.deepEqual([...user.matchAll(/data-action="([^"]+)"/g)].map(m=>m[1]),["FAQ","Wallet","Deposit"]);
 assert.equal([...h.matchAll(/data-action="HUB"/g)].length,1);
 assert.match(admin,/data-app-navigation="exit-admin"[\s\S]*navigateHomeWithinApp\(router\)/);
 assert.match(admin,/router\.push\("\/admin"\)/);
 const layout=read("components/Layout.tsx");
 assert.match(layout,/const adminHeaderNavigation = isAdminRoute && canRenderAdminPage && authSession\.status === "authenticated"/);
 assert.match(layout,/adminNavigation=\{adminHeaderNavigation\}/);
 const page=read("components/admin/AdminPage.tsx");
 assert.match(page,/!ctx\.adminHeaderNavigation && router\.pathname !== "\/admin"/);
 assert.match(page,/!ctx\.adminHeaderNavigation \? <Button[^>]*data-app-navigation="exit-admin"/);
 assert.match(read("pages/admin/users.tsx"),/!ctx\.adminHeaderNavigation \? <button/);
});

test("compact Admin titles are centered in full frame even without local actions",()=>{
 const css=read("styles/admin-primitives.css");
 const equalTracks=/grid-template-columns:\s*minmax\(0,min\(25%,7rem\)\) minmax\(0,1fr\) minmax\(0,min\(25%,7rem\)\)/;
 const compact=css.match(/\.efhc-admin-compact-navigation\s*\{([^}]+)\}/);
 const profile=css.match(/\.efhc-admin-user-profile\[data-admin-page-marker="ADM-01"\] > \.efhc-profile-topbar\s*\{([^}]+)\}/);
 assert.ok(compact);
 assert.ok(profile);
 assert.match(compact[1],equalTracks);
 assert.match(profile[1],equalTracks);
});

test("OWNER dynamic Admin sections use the shared read-only header refresh",()=>{
 const page=read("components/admin/AdminPage.tsx");
 assert.match(page,/data-admin-page-refresh="true"/);
 for(const name of ["ads","bank","bonuses","panels","referrals","reports","shop","tasks","withdrawals","withdrawals/analytics","vip-nft","efhc-deposits"]){
  assert.match(read("pages/admin/"+name+".tsx"),/onRefresh=/,name);
 }
 assert.match(read("features/admin/AdminHubPage.tsx"),/onRefresh=/);
 assert.match(read("features/admin/AdminSystemDiagnosticsPage.tsx"),/onRefresh=/);
 assert.match(read("pages/admin/users.tsx"),/AdminRefreshButton onRefresh=/);
 assert.doesNotMatch(read("pages/admin/api-workbench.tsx"),/onRefresh=/);
 assert.match(read("pages/admin/withdrawals.tsx"),/onRefresh=\{\(\) => \{ void load\(\); if \(!investigation\) void loadDashboardSnapshots/);
 assert.match(read("components/admin/AdminTonInboxHumanPanel.tsx"),/loadOperations\(appliedSearch, "fresh"\);\s*void loadSummary\("fresh"\)/);
});
test("OWNER Admin title and urgent queue controls share one horizontal row",()=>{
 assert.match(read("pages/admin/index.tsx"),/title="Админ режим"/);
 const section=read("styles/admin-primitives.css").split("/* OWNER Q1405:")[1].split("/* OWNER 23.12.2026:")[0];
 assert.match(section,/grid-template-columns:minmax\(0,1fr\) minmax\(0,1fr\)/);
 assert.match(section,/grid-row:1;\s*grid-column:2;\s*display:flex;\s*flex-direction:row/);
});
test("OWNER shared USER and Admin modal bodies ignore transient Telegram stable height",()=>{
 const page=read("pages/admin/withdrawals.tsx");
 const css=read("styles/admin-primitives.css");
 const global=read("styles/globals.css");
 assert.match(page,/surface="admin-withdraw-decision"\s*open=\{decisionOpen && selected !== null && pending === null\}/);
 assert.match(css,/max-block-size:var\(--efhc-modal-visible-cap,86vh\)!important/);
 assert.doesNotMatch(css,/tg-viewport-stable-height/);
 assert.match(global,/--efhc-modal-visible-cap: min\(86dvh, calc\(100dvh/);
 assert.match(global,/max-height: calc\(var\(--efhc-modal-visible-cap, 86vh\) - 4rem\)/);
});

// The material contract is separate from navigation and never repaints USER.
const headerMaterial=()=>readFileSync(new URL("../../../frontend/public/header-theme-material.css",import.meta.url),"utf8");
const adminActionScope='html body .efhc-independent-shell[data-interface-app-mode="admin"] .efhc-header-divider[data-shared-admin-header="true"] .efhc-game-header[data-hs] .efhc-header-action';
function headerMaterialRule(selector){
 const css=headerMaterial();
 const at=css.indexOf(selector+" {");
 assert.ok(at>css.indexOf("@layer efhc-header-material {") && at<css.indexOf("/* Only borderless PH-03"),selector);
 const opening=css.indexOf("{",at);
 return css.slice(opening+1,css.indexOf("}",opening)).trim();
}
test("ADMIN USER, payout wallet and menu share the canonical active CT background",()=>{
 const css=headerMaterial();
 const selector=adminActionScope+':is([data-action="AdminUser"],[data-action="AdminWallet"],[data-action="AdminMenu"])';
 assert.equal(headerMaterialRule(selector),"background:var(--efhc-header-plane)!important;");
 assert.match(css,/--efhc-header-plane:color-mix\(in srgb,#000000 95%,var\(--efhc-ct-accent\) 5%\)/);
 const source=read("components/GlobalHeader.tsx");
 assert.match(source,/getColorThemeDefinition\(colorThemeId\)\.accent/);
 assert.match(source,/"--efhc-ct-accent": accent/);
 assert.equal([...read("lib/colorThemeRegistry.ts").matchAll(/id: "CT-\d{2}", slot: "\d{2}", name: "[^"]+", nameRu: "[^"]+", accent: "#[0-9A-F]{6}"/g)].length,10);
});
test("ADMIN USER and Menu text alone use the active CT accent",()=>{
 const selector=adminActionScope+':is([data-action="AdminUser"],[data-action="AdminMenu"]) > span';
 assert.equal(headerMaterialRule(selector),"color:var(--efhc-header-material-accent)!important;");
 assert.match(headerMaterial(),/--efhc-header-material-accent:var\(--efhc-ct-accent\)/);
});
