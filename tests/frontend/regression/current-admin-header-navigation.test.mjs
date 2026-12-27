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
