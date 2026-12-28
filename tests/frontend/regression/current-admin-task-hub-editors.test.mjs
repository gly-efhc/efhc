import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { runInNewContext } from "node:vm";
import { test } from "node:test";
const read = path => readFileSync(new URL("../../../" + path, import.meta.url), "utf8");
const templates = read("frontend/src/lib/tasks/templates.ts");
const { adminTaskTemplateForRecord, publicTaskTemplate } = runInNewContext(
  stripTypeScriptTypes(templates.replace(/^export /gm, "")) + "\n({ adminTaskTemplateForRecord, publicTaskTemplate });",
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
  assert.match(editor, /provider.enabled \|\| provider.code === form.adPrimaryProvider \|\| provider.contract_status === "PENDING_RUNTIME_INTEGRATION"/);
  assert.match(editor, /disabled=\{provider.contract_status === "PENDING_RUNTIME_INTEGRATION"\}/);
  assert.match(editor, /form.adPrimaryProvider && !providers.some/);
});
test("Hub link cards keep position and visibility while their shared modal is opaque, themed and padded", () => {
  const page = read("frontend/src/features/admin/AdminHubPage.tsx");
  const colors = read("frontend/src/styles/admin-active-palette.css");
  const geometry = read("frontend/src/styles/admin-primitives.css");
  assert.match(page, /data-admin-hub-link-card="true"/);
  assert.match(page, /moveToPosition\(item, Number\(event.target.value\)\)/);
  assert.match(page, /void toggleVisibility\(item\)/);
  assert.match(page, /\{item.is_active \? "Скрыть" : "Показать"\}/);
  assert.match(page, /<Modal[\s\S]*?data-admin-hub-editor-modal/);
  assert.match(colors, /:has\(\[data-admin-hub-editor-modal\],\[data-admin-task-editor-portal\]\) > \.efhc-modal-sheet \{[\s\S]*?background:var\(--efhc-admin-active-plane\)!important;/);
  assert.match(geometry, /:has\(\[data-admin-hub-editor-modal\],\[data-admin-task-editor-portal\]\) > \.efhc-modal-sheet > \.efhc-modal-body \{[\s\S]*?padding:var\(--efhc-admin-ui-card-inset\)!important;/);
  assert.match(geometry, /\[data-admin-hub-link-copy\] :is\(strong,small\) \{[\s\S]*?overflow-wrap:anywhere/);
});


test("Admin Tasks keeps only the task list and compact controls without duplicated indicators", () => {
  const page = read("frontend/src/pages/admin/tasks.tsx");
  const css = read("frontend/src/styles/admin-theme03-canon.css");
  assert.doesNotMatch(page, /AdminKpiCard|tasks-summary-|efhc-admin-task-minimal-title|data-admin-task-summary=/);
  assert.match(page, /<AdminPage title="Задания"/);
  assert.match(page, /<Button className="w-full" onClick=\{openCreate\}>Создать<\/Button>/);
  assert.match(page, /data-admin-task-filters/);
  assert.match(page, /data-admin-task-catalog/);
  assert.match(css, /\.efhc-admin-task-minimal-section \{\s*margin-top:0;\s*padding:0;\s*border:0;/);
});

test("Admin Tasks card opens the existing editor while its separate menu retains all actions", () => {
  const page = read("frontend/src/pages/admin/tasks.tsx");
  const card = page.slice(page.indexOf("<article className=\"efhc-admin-task-minimal-row\""), page.indexOf("</article>"));
  assert.match(card, /<button[\s\S]*?className="efhc-admin-task-minimal-open"[\s\S]*?onClick=\{\(\) => openEdit\(task.id\)\}[\s\S]*?<\/button>\s*<details/);
  assert.doesNotMatch(card, />Изменить<|efhc-admin-task-minimal-edit/);
  assert.match(card, /void toggleTask\(task\)/);
  assert.match(card, /void confirmDelete\(task.id\)/);
  assert.match(card, /task\.bonus_efhc/);
  assert.match(card, /task\.performed_count/);
  assert.match(page, /<Modal open=\{editorMode !== null\} onClose=\{closeEditor\}/);
});
