import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const read=path=>fs.readFileSync(new URL('../../../'+path,import.meta.url),'utf8');

test('ADMIN panel results reproduce PC05 and remain read-only with two 2-column rows',()=>{
  const source=read('frontend/src/pages/admin/panels.tsx');
  const css=read('frontend/src/styles/admin-panel-card.module.css');
  const card=source.slice(source.indexOf('function AdminPanelCard('),source.indexOf('export default function AdminPanelsPage'));
  assert.match(card,/data-admin-panel-template="PC-05"/);
  assert.match(card,/text="Панель"/);
  assert.doesNotMatch(card,/Global ID|adminGlobalIdValue/);
  assert.match(card,/text="Сгенерировано kWh"/);
  assert.match(card,/panel\.archived_at \?\? panel\.expires_at/);
  assert.match(card,/active \? formatRemaining\(remaining\) : "Срок панели завершён"/);
  assert.match(card,/data-panel-countdown-live=\{active \? "client-stopwatch" : undefined\}/);
  assert.match(source,/getUTCSeconds\(\)/);
  assert.match(card,/useVisualClock\(results\.some/);
  assert.match(card,/panel\.is_active \? nowMs : 0/);
  assert.match(card,/className=\{styles.group\} data-panel-card-field="date-range"/);
  assert.match(card,/className=\{styles.group\} data-panel-card-contract="date-countdown"/);
  for(const field of ['activated-at','deactivated-at','generated-kwh','remaining-countdown']){
    assert.match(card,new RegExp('className=\\{styles.metric\\} data-panel-card-field="'+field+'"'));
  }
  assert.doesNotMatch(card,/<Button|<button|protectively_voided|dead/);
  assert.doesNotMatch(source,/dead_only|changePanelLifecycle|openPanelDecision|Мёртвые/);
  assert.match(css,/grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/);
  assert.doesNotMatch(css,/#panelsPortfolioPage|\.efhc-panel-tile/);
});

test('ADMIN panel count reads as one left-aligned row without an inner frame',()=>{
  const source=read('frontend/src/pages/admin/panels.tsx');
  const css=read('frontend/src/styles/admin-panel-card.module.css');
  assert.match(source,/<span>Найдено:<\/span>\{" "\}<strong>\{results\.length\}<\/strong>/);
  const countRule=css.match(/\.searchCount\s*\{([^}]+)\}/)?.[1]??"";
  assert.match(countRule,/display:\s*flex;/);
  assert.match(countRule,/align-items:\s*baseline;/);
  assert.match(countRule,/justify-content:\s*flex-start;/);
  assert.match(countRule,/gap:\s*\.35rem;/);
  assert.doesNotMatch(countRule,/space-between|border\s*:/);
});

test('all three retired ADMIN write routes remain absent from UI, generated seams and OpenAPI',()=>{
  const users=read('frontend/src/pages/admin/users.tsx');
  const economy=read('frontend/src/pages/admin/economy.tsx');
  assert.equal(fs.existsSync(new URL('../../../frontend/src/pages/admin/api-workbench.tsx',import.meta.url)),false);
  assert.equal(fs.existsSync(new URL('../../../frontend/src/lib/adminRouteCatalog.ts',import.meta.url)),false);
  const seams=read('frontend/src/lib/api/generated/adminSeams.ts');
  const schema=JSON.parse(read('backend/openapi/openapi.json'));
  assert.doesNotMatch(users,/activatePaidPanel|panelConfirmed|PANEL_PRICE_EFHC/);
  assert.doesNotMatch(economy,/supportsPanelLifecycleReason|panelChange|["'](?:POST|PUT|PATCH|DELETE)["']/);
  for(const route of ['/admin/panels/{panel_id}/activate','/admin/panels/{panel_id}/deactivate','/admin/users/{global_id}/panels/activate']){
    assert.ok(!economy.includes(route));
    assert.ok(!seams.includes(route));
    assert.ok(!(route in schema.paths));
  }
  assert.ok(schema.paths['/admin/panels/'].get);
  assert.ok(schema.paths['/admin/panels/{panel_id}'].get);
});
