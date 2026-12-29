import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const source=fs.readFileSync(new URL('../../../frontend/src/pages/admin/panels.tsx',import.meta.url),'utf8');
const css=fs.readFileSync(new URL('../../../frontend/src/styles/admin-panel-card.module.css',import.meta.url),'utf8');

test('compact ADMIN card keeps Global ID, two date cells and two metric cells', () => {
  assert.match(source,/Global ID \{adminGlobalIdValue/);
  assert.match(source,/className=\{styles.group\} data-panel-card-field="date-range"/);
  assert.match(source,/className=\{styles.group\} data-panel-card-contract="date-countdown"/);
  for (const field of ['activated-at','deactivated-at','generated-kwh','remaining-countdown']) {
    assert.match(source,new RegExp('className=\\{styles.metric\\} data-panel-card-field="'+field+'"'));
  }
  assert.match(css,/grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/);
  assert.doesNotMatch(css,/#panelsPortfolioPage|\.efhc-panel-tile/);
});

test('both destructive buttons require explicit server capability and no empty action row', () => {
  assert.match(source,/const lifecycleAllowed = panel\.protective_lifecycle_allowed === true/);
  assert.match(source,/\{lifecycleAllowed && \(active \|\| dead\) \? <div/);
  assert.match(source,/panel\.protective_lifecycle_allowed !== true\) return/);
  const actions=source.slice(source.indexOf('{lifecycleAllowed &&'),source.indexOf('</article>'));
  assert.match(actions,/Защитно деактивировать/);
  assert.match(actions,/Повторно активировать/);
  assert.match(actions,/\}\s*<\/div> : null\}/);
});
