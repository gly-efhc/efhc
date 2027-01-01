import assert from "node:assert/strict";
import { readFileSync, mkdtempSync, writeFileSync, rmSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execFileSync } from "node:child_process";
import { pathToFileURL } from "node:url";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import { runInNewContext } from "node:vm";
import { test } from "node:test";
const read = path => readFileSync(new URL("../../../" + path, import.meta.url), "utf8");
const templates = read("frontend/src/lib/tasks/templates.ts");
const { adminTaskTemplateForRecord, publicTaskTemplate } = runInNewContext(
  compileTestSnippet(templates.replace(/^export /gm, "")) + "\n({ adminTaskTemplateForRecord, publicTaskTemplate });",
);
test("only the five exact legacy tasks recover their canonical form, with safe partial editing in the shared modal", () => {
  const canonical = [
    ["demo_join_telegram","join_channel","telegram_join"],
    ["demo_watch_builtin","watch_ad","rewarded_ad"],
    ["demo_website_visit","visit","website_visit"],
    ["demo_partner_webapp","partner_webapp","partner_webapp"],
    ["demo_partner_bot","partner_bot","partner_bot"],
  ];
  for (const [code,kind,id] of canonical) {
    const task = { code, kind, meta: { demo: true, template_id: id }, is_active: true };
    assert.equal(adminTaskTemplateForRecord(task)?.id, id);
    assert.equal(publicTaskTemplate(task)?.id, id);
    assert.equal(adminTaskTemplateForRecord({ ...task, code: "unknown" }), null);
    assert.equal(adminTaskTemplateForRecord({ ...task, kind: "unrelated" }), null);
  }
  const page = read("frontend/src/pages/admin/tasks.tsx");
  const editor = read("frontend/src/components/admin/AdminTasksEditorPanel.tsx");
  assert.match(page, /<Modal open=\{editorMode !== null\} onClose=\{closeEditor\}/);
  assert.match(page, /data-admin-task-editor-portal="true"/);
  assert.match(editor, /adminTaskTemplateForRecord\(task\)/);
  assert.match(editor, /if \(Object.keys\(patch\).length\) await props.onUpdate\(props.task.id, patch\)/);
  const patch = editor.split("function legacyTemplatePatch")[1].split("async function submit")[0];
  assert.doesNotMatch(patch, /patch\.(?:code|title|description|kind|is_active|limit_per_user|proof_type|proof_hint)\s*=/);
  assert.match(patch, /const meta: Record<string, unknown> = \{ \.\.\.existing \}/);
  assert.match(editor, /return "efhc-input"/);
  const providerFunction = name => {const match=editor.match(new RegExp("function "+name+"\\([\\s\\S]*?\\n}"));assert.ok(match,name);return match[0];};
  const {taskProviderOptions}=runInNewContext(compileTestSnippet([providerFunction("providerLabel"),providerFunction("taskProviderOptions")].join("\n"))+"\n({taskProviderOptions});");
  const registry=read("backend/app/services/ads/provider_registry.py");
  const approved=[...registry.match(/TON_PROVIDER_CODES:[\s\S]*?= \(([\s\S]*?)\)/)[1].matchAll(/"([a-z]+)"/g)].map(m=>m[1]);
  const rows=approved.map((code,index)=>({code,title:code,enabled:index===0,is_configured:index===0,contract_status:index<3?"VERIFIED_2026_08":"PENDING_RUNTIME_INTEGRATION"}));
  rows.push({code:"builtin_timer",title:"Timer",enabled:true,is_configured:true,contract_status:"DEV_CI_ONLY"});
  const result=JSON.parse(JSON.stringify(taskProviderOptions(rows)));
  assert.deepEqual(result.map(p=>p.code),approved);
  assert.equal(result[0].label,"adsgram — подключён");
  assert.equal(result[1].label,"monetag — не подключён");
  assert.equal(result[2].label,"adexium — не подключён");
  assert.deepEqual(result.map(p=>p.disabled),[false,true,true,true,true,true,true]);
  const connected = JSON.parse(JSON.stringify(taskProviderOptions(rows.map(p=>({...p,is_configured:true})))));
  assert.deepEqual(connected.map(p=>p.disabled),[false,false,false,true,true,true,true]);
  assert.match(editor,/taskProviders.map\(\(provider\) =>/);
  assert.match(editor,/disabled=\{provider.disabled\}/);
  assert.match(editor,/form.adPrimaryProvider && !taskProviders.some/);
  assert.doesNotMatch(editor,/adFallbackEnabled|Резервные рекламные сервисы/);
  assert.match(editor,/fallback_enabled: false/);
  assert.match(read("backend/app/services/ads/ad_manager.py"),/fallback_enabled = False/);
  assert.doesNotMatch(editor, /adStartsAt|adEndsAt|datetime-local|Начало показа|Окончание показа/);
  assert.match(editor, /delete clean.starts_at;[\s\S]*?delete clean.ends_at;/);
  assert.match(editor, /Просмотров в сутки/);
  assert.match(editor, /dailyLimit > 100/);
});
test("Hub link cards keep position and visibility while their shared modal is opaque, themed and padded", () => {
  const page = read("frontend/src/features/admin/AdminHubPage.tsx");
  const colors = read("frontend/src/styles/admin-active-palette.css");
  const geometry = read("frontend/src/styles/admin-primitives.css");
  assert.match(page, /<AdminPage title="Центр ссылок HUB"/);
  assert.match(page, /title="Центр ссылок HUB"/);
  assert.match(page, /efhc_buy: "Shop"/);
  assert.match(page, /data-admin-hub-link-card="true"/);
  assert.match(page, /moveToPosition\(item, Number\(event.target.value\)\)/);
  assert.match(page, /void toggleVisibility\(item\)/);
  assert.match(page, /\{item.is_active \? "Скрыть" : "Показать"\}/);
  assert.match(page, /<Modal[\s\S]*?data-admin-hub-editor-modal/);
  assert.match(colors, /:has\(\[data-admin-hub-editor-modal\],\[data-admin-task-editor-portal\]\) > \.efhc-modal-sheet \{[\s\S]*?background:var\(--efhc-admin-active-plane\)!important;/);
  assert.match(geometry, /:has\(\[data-admin-hub-editor-modal\],\[data-admin-task-editor-portal\]\) > \.efhc-modal-sheet > \.efhc-modal-body \{[\s\S]*?padding:var\(--efhc-admin-ui-card-inset\)!important;/);
  assert.match(geometry, /\[data-admin-hub-link-copy\] :is\(strong,small\) \{[\s\S]*?overflow-wrap:anywhere/);
});


test("Admin Tasks mobile geometry uses the active React stylesheet and preserves separate compact rows", (t) => {
  const page = read("frontend/src/pages/admin/tasks.tsx");
  const css = read("frontend/src/styles/admin-primitives.css");
  assert.match(read("frontend/src/pages/_app.tsx"), /import "\.\.\/styles\/admin-primitives\.css"/);
  assert.doesNotMatch(page, /AdminKpiCard|tasks-summary-|efhc-admin-task-minimal-title|data-admin-task-summary=/);
  assert.match(page, /<AdminPage title="Задания"/);
  assert.match(page, /<Button className="w-full" onClick=\{openCreate\}>Создать<\/Button>/);
  assert.match(page, /data-admin-task-filters/);
  assert.match(page, /data-admin-task-catalog/);
  assert.match(css, /\[data-admin-tasks-surface\] \.efhc-admin-task-minimal-section \{[\s\S]*?padding:0!important;\s*border:0!important;/);
  assert.match(css, /grid-template-areas:"name status" "meta meta"/);
  const chrome = [process.env.CHROME_BIN,"/usr/bin/google-chrome","/usr/bin/google-chrome-stable","/usr/bin/chromium","/usr/bin/chromium-browser"].find(p => p && existsSync(p));
  if (!chrome) {
    if (process.env.CI) assert.fail("ADM-06 rendered regression requires the native Chromium executable");
    t.skip("Native Chromium executable unavailable locally; CI must run the rendered check");
    return;
  }
  const dir = mkdtempSync(join(tmpdir(),"efhc-admin-task-geometry-"));
  try {
    const rows = ["Просмотр рекламы","Запустить приложение","Перейти на сайт","Открыть приложение и ознакомиться","Вступить в Telegram группу/канал"];
    const cards = rows.map((name,i)=>`<article class="efhc-admin-task-minimal-row" data-admin-task-row="${i}" data-admin-primitive="card"><button type="button" class="efhc-admin-task-minimal-open"><span class="efhc-admin-task-minimal-copy"><span class="efhc-admin-task-minimal-name">${name}</span><span class="efhc-admin-task-minimal-meta">0.01000000 EFHCb · выполнено 312</span></span><span class="efhc-admin-task-minimal-status"><span class="efhc-admin-ui-status efhc-admin-ui-tone--active">Активно</span></span></button><details class="efhc-admin-task-more"><summary class="efhc-admin-task-more-button">⋮</summary><div class="efhc-admin-task-more-menu"><button type="button">Отключить</button><button type="button">Удалить</button></div></details></article>`).join("");
    const frozenCss = read("frontend/src/pages/_app.tsx").match(/href=\{`[^`]*\/([^/`]+\.css)`\}\s+data-efhc-visual-authority=/)?.[1];
    assert.ok(frozenCss,"Active reference stylesheet is not declared");
    const sheets = [`frontend/public/${frozenCss}`,"frontend/src/styles/admin-active-palette.css","frontend/src/styles/admin-primitives.css","frontend/public/react-runtime-layout.css","frontend/public/frame-thickness-contract.css"].map(path=>`<style>${read(path).replace(/<\/style/gi,"<\\/style")}</style>`).join("");
    const dismissalScript = compileTestSnippet(read("frontend/src/lib/tasks/adminTaskMenu.ts").replace(/^export /gm, ""));
    // Render the exact Admin class/element relationship in a local fixture, not a live user session.
    const fixture = `<!doctype html><html data-admin-active-color-theme-id="CT-03"><head><meta charset="utf-8"><style>body{margin:8px;font-family:Arial,sans-serif}.efhc-independent-shell{width:100%}</style>${sheets}</head><body><div class="efhc-independent-shell" data-interface-app-mode="admin"><main data-admin-module-root="true"><div class="efhc-admin-shell" data-admin-page-marker="ADM-06" data-admin-theme-surface="true"><div data-admin-tasks-surface><section class="efhc-admin-task-minimal-section" data-admin-task-minimal-section><div class="efhc-admin-task-minimal-list" data-admin-task-catalog>${cards}</div></section></div></div></main></div><script>${dismissalScript}
window.addEventListener('load',()=>{
  const dispose=bindAdminTaskMenuDismissal(document);
  const cards=[...document.querySelectorAll('[data-admin-task-row]')];
  const first=cards[0].querySelector('details'),second=cards[1].querySelector('details');
  const editor=cards[1].querySelector('.efhc-admin-task-minimal-open');
  let edits=0,actions=0,closedBeforeAction=true;
  editor.addEventListener('click',()=>edits++);
  first.querySelectorAll('.efhc-admin-task-more-menu button').forEach(button=>button.addEventListener('click',()=>{
    closeAdminTaskMenu(button);
    closedBeforeAction=closedBeforeAction&&!first.open;
    actions++;
  }));
  const tap=element=>{
    element.dispatchEvent(new PointerEvent('pointerdown',{bubbles:true,cancelable:true,pointerType:'touch'}));
    element.click();
  };
  tap(first.querySelector('summary'));
  const opened=first.open;
  tap(editor);
  const firstOutsideConsumed=!first.open&&edits===0;
  tap(editor);
  const nextTapNormal=edits===1;
  tap(first.querySelector('summary'));
  tap(second.querySelector('summary'));
  const otherMenuConsumed=!first.open&&!second.open;
  tap(first.querySelector('summary'));
  tap(first.querySelectorAll('.efhc-admin-task-more-menu button')[0]);
  const toggleWorked=actions===1&&!first.open;
  tap(first.querySelector('summary'));
  tap(first.querySelectorAll('.efhc-admin-task-more-menu button')[1]);
  const deleteWorked=actions===2&&!first.open;
  dispose();
  const behavior={opened,firstOutsideConsumed,nextTapNormal,otherMenuConsumed,toggleWorked,deleteWorked,closedBeforeAction};
  const rect=e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,right:r.right,bottom:r.bottom}};const section=document.querySelector('[data-admin-task-minimal-section]');parent.postMessage({width:innerWidth,behavior,border:getComputedStyle(section).borderTopWidth,padding:getComputedStyle(section).paddingTop,rows:[...document.querySelectorAll('[data-admin-task-row]')].map(row=>{const name=row.querySelector('.efhc-admin-task-minimal-name'),meta=row.querySelector('.efhc-admin-task-minimal-meta'),status=row.querySelector('.efhc-admin-task-minimal-status'),menu=row.querySelector('summary'),open=row.querySelector('.efhc-admin-task-minimal-open');return {name:rect(name),meta:rect(meta),status:rect(status),menu:rect(menu),row:rect(row),display:getComputedStyle(open).display,align:getComputedStyle(open).textAlign}})},'*')});</script></body></html>`;
    writeFileSync(join(dir,"frame.html"), fixture);
    writeFileSync(join(dir,"index.html"), '<!doctype html><meta charset="utf-8"><pre id="result"></pre><script>const rows=[];window.addEventListener("message",e=>{if(e.data&&e.data.rows){rows.push(e.data);document.getElementById("result").textContent=JSON.stringify(rows)}});</script>'+[320,360,390,430].map(w=>`<iframe width="${w}" height="800" src="frame.html"></iframe>`).join(""));
    const html = execFileSync(chrome, ["--headless","--no-sandbox","--disable-gpu","--disable-dev-shm-usage","--disable-background-networking","--allow-file-access-from-files","--virtual-time-budget=4000","--dump-dom",pathToFileURL(join(dir,"index.html")).href], {encoding:"utf8",timeout:30000,maxBuffer:8*1024*1024,stdio:["ignore","pipe","ignore"]});
    const encoded = html.match(/<pre id="result">([^<]+)<\/pre>/)?.[1];
    assert.ok(encoded,"ADM-06 geometry fixture did not render");
    const measured=JSON.parse(encoded).sort((a,b)=>a.width-b.width);
    assert.deepEqual(measured.map(x=>x.width),[320,360,390,430]);
    for (const result of measured) {
      assert.equal(result.border,"0px"); assert.equal(result.padding,"0px");
      assert.deepEqual(result.behavior,{opened:true,firstOutsideConsumed:true,nextTapNormal:true,otherMenuConsumed:true,toggleWorked:true,deleteWorked:true,closedBeforeAction:true});
      assert.equal(result.rows.length,rows.length);
      for(const row of result.rows){
        assert.equal(row.display,"grid"); assert.equal(row.align,"left");
        assert.ok(row.name.bottom<=row.meta.y+1 && row.status.bottom<=row.meta.y+1 && row.name.right<=row.status.x+1 && Math.abs(row.name.y-row.status.y)<=1 && row.status.right<=row.menu.x+1 && row.meta.right<=row.menu.x+1 && row.menu.right<=row.row.right+1,JSON.stringify({width:result.width,row}));
      }
    }
  } finally { rmSync(dir,{recursive:true,force:true}); }
});

test("Admin Tasks card opens the existing editor while its separate menu retains all actions", () => {
  const page = read("frontend/src/pages/admin/tasks.tsx");
  const card = page.slice(page.indexOf("<article className=\"efhc-admin-task-minimal-row\""), page.indexOf("</article>"));
  assert.match(card, /<button[\s\S]*?className="efhc-admin-task-minimal-open"[\s\S]*?onClick=\{\(\) => openEdit\(task.id\)\}[\s\S]*?<\/button>\s*<details/);
  assert.doesNotMatch(card, />Изменить<|efhc-admin-task-minimal-edit/);
  assert.match(page, /useEffect\(\(\) => bindAdminTaskMenuDismissal\(document\), \[\]\)/);
  assert.match(card, /closeAdminTaskMenu\(event.currentTarget\); void toggleTask\(task\)/);
  assert.match(card, /closeAdminTaskMenu\(event.currentTarget\); void confirmDelete\(task.id\)/);
  assert.match(card, /task\.bonus_efhc/);
  assert.match(card, /task\.performed_count/);
  assert.match(page, /<Modal open=\{editorMode !== null\} onClose=\{closeEditor\}/);
});

test("Admin task create and the explicit type and provider pickers are centered, framed and blurred",()=>{
 const page=read("frontend/src/pages/admin/tasks.tsx"),editor=read("frontend/src/components/admin/AdminTasksEditorPanel.tsx");
 const select=read("frontend/src/components/admin/AdminThemedSelect.tsx"),css=read("frontend/src/styles/admin-primitives.css");
 assert.match(page,/data-admin-task-editor-mode=\{editorMode\}/);
 assert.match(editor,/<AdminThemedSelect aria-label="Рекламный сервис" blurBackdrop/);
 assert.match(editor,/<AdminThemedSelect aria-label="Тип задания" blurBackdrop/);
 assert.match(page,/surface=\{editorMode === "create" \? "admin-task-create" : "admin-centered"\}/);
 assert.match(select,/blurBackdrop\?: boolean/);
 assert.match(select,/data-admin-select-blur=\{props.blurBackdrop \? "true" : undefined\}/);
 const create=css.split('.efhc-modal-overlay:has([data-admin-task-editor-mode="create"]) {')[1]?.split("}")[0];
 assert.ok(create);assert.match(create,/align-items:center;/);assert.match(create,/backdrop-filter:blur\(8px\)/);
 assert.match(css,/\[data-modal-surface="admin-task-create"\] > .efhc-modal-sheet \{\s*border:1px solid var\(--efhc-admin-canon-border-strong\)!important;/);
 assert.match(select,/disabled=\{option.disabled\}/);
 assert.match(css,/\.efhc-admin-themed-select-option:disabled \{opacity:\.5;\}/);
 const blur=css.split('.efhc-modal-overlay[data-modal-surface="admin-select"]:has([data-admin-select-blur="true"]) {')[1]?.split("}")[0];
 assert.ok(blur);assert.match(blur,/backdrop-filter:blur\(8px\)/);
});

test("Centered modal layouts never start a drag while bottom sheets keep their existing behavior",()=>{
 const modal=read("frontend/src/components/ui/Modal.tsx");
 const source=modal.match(/function modalOverlayIsCentered\([\s\S]*?\n}/)[0];
 for (const [style,expected] of [[{display:"flex",flexDirection:"row",alignItems:"center",justifyContent:"center"},true],[{display:"flex",flexDirection:"row",alignItems:"flex-end",justifyContent:"center"},false],[{display:"flex",flexDirection:"column",alignItems:"center",justifyContent:"safe center"},true],[{display:"grid",flexDirection:"row",alignItems:"center",justifyContent:"normal"},true]]) {
   const centered=runInNewContext(compileTestSnippet(source)+"\nmodalOverlayIsCentered;",{window:{getComputedStyle:()=>style}});
   assert.equal(centered({}),expected);
   assert.equal(centered(null),false);
 }
 assert.match(modal,/const onDragStart[\s\S]*?if \(modalOverlayIsCentered\(overlayRef.current\)\) return;/);
 assert.match(modal,/const onDragMove[\s\S]*?if \(modalOverlayIsCentered\(overlayRef.current\)\) \{[\s\S]*?sheet.style.transform = "";/);
});

test("Only approved additional Admin dialogs opt into fixed central placement",()=>{
 const targets=[["frontend/src/features/admin/AdminHubPage.tsx",/<Modal\s+surface="admin-centered"\s+open=\{mode !== null\}/],["frontend/src/components/admin/AdminConfirmDialog.tsx",/<Modal surface="admin-centered" open=\{props.open\}/],["frontend/src/components/admin/AdminTonInboxHumanPanel.tsx",/<Modal surface="admin-centered" open=\{reconcileOpen\}/],["frontend/src/components/admin/AdminPromptModal.tsx",/surface=\{props.centered \? "admin-centered" : undefined\}/]];
 for(const [path,pattern] of targets)assert.match(read(path),pattern,path);
 const panels=read("frontend/src/pages/admin/panels.tsx");
 assert.doesNotMatch(panels,/<(?:Modal|AdminPromptModal|AdminConfirmDialog)\b/);
 const shop=read("frontend/src/pages/admin/shop.tsx");
 assert.doesNotMatch(shop,/<AdminPromptModal\b|forceFulfillOrder|ADMIN_SHOP_ORDERS_ORDER_ID_FORCE_FULFILL_PATH/);
 assert.match(shop,/<Modal surface="admin-centered" open=\{Boolean\(selectedOrder\)\}/);
 assert.doesNotMatch(panels,/ADMIN_PANELS_PANEL_ID_(?:ACTIVATE|DEACTIVATE)_PATH/);
 const css=read("frontend/src/styles/admin-primitives.css");
 const rule=css.split('.efhc-modal-overlay[data-modal-surface="admin-centered"] {')[1]?.split("}")[0];
 assert.ok(rule);assert.match(rule,/align-items:center!important/);assert.doesNotMatch(rule,/backdrop-filter/);
 const sheet=css.split('.efhc-modal-overlay[data-modal-surface="admin-centered"] > .efhc-modal-sheet {')[1]?.split("}")[0];
 assert.match(sheet,/transform:none!important/);
 const economy=read("frontend/src/pages/admin/economy.tsx");
 // OWNER approved the single in-app year/month picker, not other economy dialogs.
 assert.match(economy,/<Modal surface="admin-select" open=\{open && Boolean\(today\)\}/);
 assert.equal([...economy.matchAll(/<Modal\b/g)].length,1);
 assert.match(economy,/data-admin-economy-period-picker="true"/);
 assert.doesNotMatch(economy,/surface="admin-centered"|<(?:AdminPromptModal|AdminConfirmDialog)\b/);
 assert.doesNotMatch(read("frontend/src/components/Layout.tsx"),/surface="admin-centered"/);
});
