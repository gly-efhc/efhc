import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
const read=p=>readFileSync(new URL('../../../'+p,import.meta.url),'utf8');
const editor=read('frontend/src/components/admin/AdminTasksEditorPanel.tsx');
const picker=editor.slice(editor.indexOf('function AdminTaskAudiencePicker'),editor.indexOf('export function AdminTasksEditorPanel'));
const css=read('frontend/src/styles/admin-primitives.css');
const options=read('frontend/src/lib/tasks/templates.ts').match(/export const TASK_AUDIENCE_LANGUAGES = \[([\s\S]*?)\] as const/)[1];
const flags=read('frontend/src/lib/languagePresentation.ts');
test('audience list uses the app flag catalog and explicit multiple-choice checkmarks',()=>{
 const codes=[...options.matchAll(/\["([^"]+)",/g)].map(x=>x[1]);
 assert.equal(codes.length,22);assert.equal(new Set(codes).size,22);
 for(const code of codes.filter(x=>x!=='pt-BR'))assert.ok(flags.includes(code+':'),code);
 assert.ok(editor.includes('import { languageFlag } from "../../lib/languagePresentation"'));
 assert.ok(picker.includes('code === "pt-BR" ? "🇧🇷" : languageFlag(code)'));
 assert.ok(picker.includes('data-admin-task-audience-list'));
 assert.ok(picker.includes('data-admin-task-audience-flag'));
 assert.ok(picker.includes('aria-pressed={selected}'));
 assert.ok(picker.includes('{selected ? "✓" : ""}'));
 assert.ok(picker.includes('setDraft([])'));assert.ok(picker.includes('props.onChange(draft)'));
 assert.ok(!picker.includes('grid-cols-2'));assert.ok(!picker.includes('"○"'));
});
test('audience row and scroll layout are scoped to the Admin audience picker',()=>{
 const scope=css.slice(css.indexOf('/* ADMIN audience language list:'));
 assert.ok(scope.includes('[data-admin-task-audience-list]'));
 assert.ok(scope.includes('grid-template-columns:1.5rem minmax(0,1fr) 1rem'));
 assert.ok(scope.includes('overflow-y:auto'));assert.ok(scope.includes('overscroll-behavior-y:contain'));
 assert.ok(scope.includes('[aria-pressed="true"]'));
});
