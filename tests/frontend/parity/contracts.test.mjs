import { compileTestSource } from "../helpers/test-compiler.mjs";
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import vm from 'node:vm';
import {createRequire} from 'node:module';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {expectedSelectionOrder} from './progress-order.mjs';
const root=fileURLToPath(process.env.EFHC_FRONTEND_TEST_ROOT ? pathToFileURL(process.env.EFHC_FRONTEND_TEST_ROOT.replace(/\/$/, '') + '/') : new URL('../../../frontend/',import.meta.url));
const require=createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL('../../../frontend/package.json',import.meta.url));

const cache=new Map();
function load(relative){
 const filename=path.resolve(root,relative);
 if(cache.has(filename))return cache.get(filename).exports;
 const module={exports:{}};cache.set(filename,module);
 const code=compileTestSource(fs.readFileSync(filename,'utf8'));
 const localRequire=name=>name.startsWith('.')?load(path.relative(root,path.resolve(path.dirname(filename),name+'.ts'))):require(name);
 vm.runInThisContext(`(function(require,module,exports){${code}\n})`,{filename})(localRequire,module,module.exports);
 return module.exports;
}
const canon=JSON.parse(fs.readFileSync(new URL('./source-interface-contract.json',import.meta.url)));
const registry=load('src/lib/interfaceVariantRegistry.ts');
const colors=load('src/lib/colorThemeRegistry.ts');
const headers=load('src/lib/headerThemeComposition.ts');
const json=value=>JSON.parse(JSON.stringify(value));
test('PA-01 current source and delivered public stylesheet stay connected',()=>{
 const source=fs.readFileSync(path.join(root,'src/styles/panels-layout.css'),'utf8');
 const delivered=fs.readFileSync(path.join(root,'public/responsive-layout.css'),'utf8');
 const start='/* BEGIN SOURCE: src/styles/panels-layout.css */\n';
 const end='/* END SOURCE: src/styles/panels-layout.css */';
 assert.equal(delivered.split(start).length,2);assert.equal(delivered.split(end).length,2);
 assert.equal(delivered.split(start)[1].split(end)[0],source,'Pages must receive the actual corrected source CSS');
});
test('Portfolio color bridge preserves accepted geometry rules and contains no sizing changes',()=>{
 const source=fs.readFileSync(path.join(root,'src/styles/panels-layout.css'),'utf8');
 const start='/* RECON_CYCLE_0024/02 — source Portfolio chroma bridge.';
 const end='/* PC-01 source shows plain countdown text';
 const bridge=source.split(start)[1].split(end)[0];
 const before=source.split(start)[0],after=end+source.split(end)[1];
 const accepted=(before+after).slice(before.indexOf('/* RECON_CYCLE_0011:'));
 assert.equal(crypto.createHash('sha256').update(accepted.replace(/\s+/g,'')).digest('hex'),'e759f04a3a87f4cd8d645e56f99afb79fee309d40e5ba263fa071e42e13ad88c','accepted PC source geometry/selectors unchanged after whitespace normalization');
 const allowed=new Set(['background-image','background-color','background','border-color','color','box-shadow','text-shadow']);
 for(const [,body] of bridge.matchAll(/\{([^{}]*)\}/g))for(const [,property] of body.matchAll(/([\w-]+)\s*:/g))assert.ok(allowed.has(property),`geometry declaration in color-only bridge: ${property}`);
 const fixture=JSON.parse(fs.readFileSync(new URL('./panels-hero-reference.json',import.meta.url)));
 assert.deepEqual(fixture.cases.map(c=>c.selection),canon.REGISTRY.PH.slice(1,6)); // accepted current fixture; two OWNER-authored headers are independent
});
test('OWNER shared progress library exposes 24 positions with independent PB/RP identities',()=>{
 const expected=expectedSelectionOrder('PB',canon);
 assert.deepEqual(json(registry.INTERFACE_VARIANT_REGISTRY.PB),expected);
 assert.equal(registry.getInterfaceVariantAuthoredSlotCount('PB'),24,'hidden empty positions remain');
 assert.equal(registry.getInterfaceVariantAuthoredSlotCount('RP'),24);
 for(const id of canon.REGISTRY.PB.filter(id=>!expected.includes(id)))assert.equal(registry.normalizeInterfaceVariant('PB',id),'PB-01','retired choice still selectable');
});
test('USER available-height source is delivered byte-for-byte',()=>{
 const source=fs.readFileSync(path.join(root,'src/styles/user-available-height.css'),'utf8').trimEnd();
 const delivered=fs.readFileSync(path.join(root,'public/responsive-layout.css'),'utf8');
 const begin='/* BEGIN SOURCE: src/styles/user-available-height.css */\n';
 const end='\n/* END SOURCE: src/styles/user-available-height.css */';
 assert.equal(delivered.split(begin).length,2,'duplicate/missing height authority');
 assert.equal(delivered.split(begin)[1].split(end)[0],source);
});
test('OWNER: first ten progress positions are accepted CT starters; all saved IDs retain their models',()=>{
 for(const group of ['PB','RP']){
  const expected=expectedSelectionOrder(group,canon);
  assert.deepEqual(json(registry.INTERFACE_VARIANT_SLOT_REGISTRY[group]),expected,`${group} dot positions`);
  for(let i=0;i<expected.length;i++){
   const selected=expected[i];
   assert.equal(registry.cycleInterfaceVariant({...canon.DEFAULTS,[group]:selected},group,1)[group],expected[(i+1)%expected.length]);
   assert.equal(registry.cycleInterfaceVariant({...canon.DEFAULTS,[group]:selected},group,-1)[group],expected[(i+expected.length-1)%expected.length]);
   assert.equal(registry.normalizeInterfaceVariants({[group]:selected})[group],selected,'saved selection migrated unnecessarily');
   assert.equal(registry.resolveInterfaceVariantStyle(group,selected),canon.SOURCE_STYLE[group][selected]||selected);
  }
 }
});
test('Exchange hides retired variants without reusing their persisted identities',()=>{
 const active=['XH-01','XH-03','XH-06','XH-02','XH-05','XH-24'];
 assert.deepEqual(registry.getInterfaceVariantSelectionOrder('XH'),active);
 assert.deepEqual(registry.INTERFACE_VARIANT_SLOT_REGISTRY.XH,active);
 assert.equal(registry.getInterfaceVariantAuthoredSlotCount('XH'),active.length);
 assert.deepEqual(active.map(id=>registry.resolveInterfaceVariantStyle('XH',id)),['XH-01','XH-04','XH-12','XH-02','XH-10','XH-01']);
 for(const id of ['XH-04']) assert.equal(registry.normalizeInterfaceVariant('XH',id),'XH-01');
 for(const [i,id] of active.entries()){
  assert.equal(registry.normalizeInterfaceVariant('XH',id),id);
  assert.equal(registry.cycleInterfaceVariant({...canon.DEFAULTS,XH:id},'XH',1).XH,active[(i+1)%active.length]);
 }
});
test('OWNER navigation starts with the clean design and preserves saved identities',()=>{
 const ids=['BN-08','BN-01','BN-02','BN-03','BN-04','BN-06','BN-05','BN-07','BN-24'];
 assert.deepEqual(registry.getInterfaceVariantSelectionOrder('BN'),ids);
 assert.deepEqual(registry.INTERFACE_VARIANT_SLOT_REGISTRY.BN,ids);
 assert.deepEqual(ids.map(id=>registry.resolveInterfaceVariantStyle('BN',id)),['BN-23','BN-02','BN-01','BN-03','BN-21','BN-22','BN-13','BN-10','BN-23']);
 assert.equal(registry.normalizeInterfaceVariant('BN','BN-05'),'BN-05');
 assert.equal(registry.normalizeInterfaceVariant('BN','BN-01'),'BN-01');
 assert.equal(registry.normalizeInterfaceVariant('BN',undefined),'BN-08');
 assert.equal(registry.normalizeInterfaceVariant('BN','BN-08'),'BN-08');
 assert.equal(registry.cycleInterfaceVariant({...canon.DEFAULTS,BN:'BN-07'},'BN',1).BN,'BN-24');
 assert.equal(registry.cycleInterfaceVariant({...canon.DEFAULTS,BN:'BN-08'},'BN',1).BN,'BN-01');
});
test('source model bindings and other families remain intact after OWNER catalog cleanup',()=>{
 const catalog={...canon.REGISTRY,PB:expectedSelectionOrder('PB',canon),RP:expectedSelectionOrder('RP',canon)};
 assert.deepEqual(json(registry.INTERFACE_VARIANT_REGISTRY),catalog);
 assert.deepEqual(json(registry.INTERFACE_VARIANT_STYLE_BINDINGS),canon.SOURCE_STYLE);
 assert.deepEqual(json(registry.DEFAULT_INTERFACE_VARIANTS),canon.DEFAULTS);
 for(const [group,variants] of Object.entries(catalog))for(const selection of variants){
  const order=expectedSelectionOrder(group,canon);
  assert.equal(registry.resolveInterfaceVariantStyle(group,selection),canon.SOURCE_STYLE[group][selection]||selection,`${group}/${selection}`);
  const next=registry.cycleInterfaceVariant({...canon.DEFAULTS,[group]:selection},group,1);
  assert.equal(next[group],order[(order.indexOf(selection)+1)%order.length]);
  assert.equal(registry.cycleInterfaceVariant(next,group,-1)[group],selection);
 }
});
test('header composition uses each canonical selection once',()=>{
 for(const selection of canon.REGISTRY.HS){
  const expected=canon.HEADER_THEME_COMPOSITION[canon.SOURCE_STYLE.HS[selection]||selection];
  const actual=headers.resolveHeaderThemeComposition(selection);
  assert.deepEqual({shell:actual.shell,hb:actual.balance,sc:actual.statuses},expected);
 }
});
test('ten color palettes and runtime projections match the current canonical registry',()=>{
 assert.equal(colors.COLOR_THEME_CATALOG.length,10);
 for(const expected of canon.COLOR_THEME_CATALOG){
  const actual=colors.getColorThemeDefinition(expected.id);
  assert.equal(actual.accent,expected.accent);
  assert.equal(colors.runtimeLegacyThemeIdForColorTheme(expected.id),canon.COLOR_TO_RUNTIME_LEGACY_THEME[expected.id]);
  const next=colors.cycleColorThemeRecord(expected.id,1);
  assert.equal(colors.cycleColorThemeRecord(next.id,-1).id,expected.id);
 }
});
test('current USER and Shop stylesheet owners deliver their runtime CSS',()=>{
 const owners=[
  ['src/pages/_app.tsx','FRONTEND_'],
  ['src/components/ShopLayout.tsx','SHOP_'],
 ];
 for(const [owner,stem] of owners){
  const source=fs.readFileSync(path.join(root,owner),'utf8');
  const links=[...source.matchAll(/<link\s+rel="stylesheet"\s+href=\{\x60\$\{router\.basePath\}\/([A-Za-z0-9_-]+\.css)\x60\}/g)];
  const names=[...new Set(links.map(match=>match[1]).filter(name=>name.startsWith(stem)))];
  assert.equal(names.length,1,owner+' must link exactly one current runtime stylesheet');
  const name=names[0];
  const css=fs.readFileSync(path.join(root,'public',name),'utf8');
  assert.ok(css.trim().length>0 && css.includes('{') && css.includes('}'),name+' runtime stylesheet is missing/empty');
 }
 // Actual current layout, palette, geometry and rendering are covered by
 // independent source and rendered suites; no archived HTML byte-hash gate.
});

test('rank selections preserve accepted current style identities',()=>{
 for(const selection of canon.REGISTRY.KG)assert.equal(registry.rankStyleId(selection),canon.RANK_STYLE_ID_BY_SELECTION[selection]);
});

// OWNER explicitly replaces dot positioning; retain its new renderer
// checksum and independent behavioral geometry guards. Provider checksum now records the OWNER-approved CT02 preset and persistence.
// Shop canonical route exclusion adds /shop; the legacy route remains excluded during compatibility transition.
// Preserve rollback state/DOM. OWNER subsequently authorized progress ordering
// and four Energy unit text wrappers; physical models stay covered above.
test('OWNER-rejected progress and Header adapters stay detached after rollback',()=>{
 const expected={"src/components/interface-settings/InterfaceCustomizationProvider.tsx": "1f675259d903d7d7f7788414906c466fbfd40b5e1b726f94105b43c6a02b9c85", "src/components/interface-settings/InterfaceVariantDotsLayer.tsx": "6e33cbe39795db57cf3eb24063901b7116398ffde5d92d5521d4534877f02120"};
 for(const [file,hash] of Object.entries(expected))assert.equal(crypto.createHash('sha256').update(fs.readFileSync(path.join(root,file))).digest('hex'),hash,file);
 const app=fs.readFileSync(path.join(root,'src/pages/_app.tsx'),'utf8');
 assert.doesNotMatch(app,/v866-react-progress\.css|react-header-transparent\.css/);
 assert.equal(registry.INTERFACE_VARIANT_REGISTRY.PB.length,24);
 assert.equal(registry.INTERFACE_VARIANT_REGISTRY.RP.length,24);
 // OWNER authorizes data/render lifecycle changes. Protect the exact accepted
 // stage JSX from 4af1880 except for the approved removal of the Russian aria-label.
 const energy=fs.readFileSync(path.join(root,'src/pages/index.tsx'),'utf8');
 const start=energy.indexOf('  return (\n    <section\n');
 const end=energy.indexOf('\nconst LiveEnergyHeroAndProgress');
 assert.ok(start>=0 && end>start);
 assert.doesNotMatch(energy.slice(start,end), /До следующего уровня/);
 assert.equal(crypto.createHash('sha256').update(energy.slice(start,end)).digest('hex'),
  'ad05241bec72a9a67ae0a002257b7b60959cca83f7af0e38f3ca6a82edd94f4d',
  'Accepted Energy stage JSX must retain the baseline with stable semantic attributes');
});

// Execute the current Energy useMemo callback, never a duplicate calculation.
// It must preserve SSR hydration, resume fractional D8 accrual after mount,
// stop at expiry, and use the server checkpoint across 30-second refetches.
test('Energy initial SSR/hydration D8 snapshot is deterministic and generation resumes after mount',()=>{
 const source=fs.readFileSync(path.join(root,'src/pages/index.tsx'),'utf8');
 const open='  const localEnergyScaled = useMemo(() => {\n';
 const close='  }, [e0ScaledRaw, props.server_now_iso, props.snapshot_updated_at_ms, projectUntilMs, clientNowMs, vScaled, props.continuation, props.panelRate]);';
 assert.equal(source.split(open).length,2,'Energy callback must have one definition');
 const rest=source.split(open)[1];
 assert.equal(rest.split(close).length,2,'Energy callback boundary changed');
 const callback=new Function(
   'e0ScaledRaw','clientNowMs','props',
   'energyElapsedSinceSnapshotMs','projectEnergyD8','projectUntilMs','vScaled',
   'projectContinuationD8','continuationElapsedUs','toScaled',
   rest.split(close)[0]
 );
 const {energyElapsedSinceSnapshotMs,projectEnergyD8,projectContinuationD8,continuationElapsedUs,exactD8}=load('src/lib/energyProjection.ts');
 const origin=Date.parse('2026-11-08T12:00:00.000Z');
 const rate=44000n,base=812312345678n;
 const invoke=(mounted,elapsed,confirmed=base,limit=Infinity,boundary=origin,continuation)=>callback(
   confirmed,mounted ? origin+elapsed : 0,
   {server_now_iso:new Date(boundary).toISOString(),snapshot_updated_at_ms:boundary+100,continuation,panelRate:"0.00044000"},
   energyElapsedSinceSnapshotMs,projectEnergyD8,limit,rate,
   projectContinuationD8,continuationElapsedUs,exactD8
 );
 assert.equal(invoke(0,0),base,'SSR must display only the confirmed snapshot');
 assert.equal(invoke(0,50),base,'hydration must not advance with a different clock');
 assert.equal(invoke(1,1),base+44n,'post-mount tick resumes generation at exact D8 precision');
 assert.equal(invoke(2,100),base+4400n,'subsequent ticks continue generation');
 assert.equal(invoke(2,100,base,25),base+1100n,'known expiry stops projection');
 assert.equal(invoke(2,1500),base+66000n,'no artificial smoothing overrides server truth');
 assert.equal(invoke(2,100,base-500n),base-500n+4400n,'genuine server correction down is respected');
 const updatedAt30s=origin+30000;
 const confirmedAt30s=base+rate*30n;
 assert.equal(invoke(2,30500),invoke(2,30500,confirmedAt30s,Infinity,updatedAt30s),
   'refetch at the same wall time must not jump or double-generate');
 const start=BigInt(origin)*1000n;
 const continuation={as_of_us:String(start),exchanged_kwh_total:"0.00000000",active_panels:[
   {panel_id:"1",generated_kwh:"0.00000000",remainder:0,expires_at_us:String(start+25_000n)},
   {panel_id:"2",generated_kwh:"0.00000000",remainder:0,expires_at_us:String(start+75_000n)}
 ]};
 assert.equal(invoke(0,100,base,25,origin,continuation),base);
 assert.equal(invoke(1,100,base,25,origin,continuation),base+4400n,
   'each panel accrues up to its own confirmed expiry without using the aggregate fallback cap');
});


test('Ranks six-slot catalog preserves retained physical identities and migrates saved choices',()=>{
 const previous=['KG-01','KG-02','KG-03','KG-03','KG-01','KG-01','KG-04','KG-05','KG-06','KG-01'];
 const seven=['KG-01','KG-02','KG-03','KG-03','KG-04','KG-05','KG-06'];
 assert.equal(registry.getInterfaceVariantAuthoredSlotCount('KG'),6);
 assert.deepEqual(json(registry.INTERFACE_VARIANT_REGISTRY.KG),['KG-01','KG-02','KG-03','KG-04','KG-05','KG-06']);
 assert.deepEqual(previous.map((_,i)=>registry.migratePreviousRankSelection('KG-'+String(i+1).padStart(2,'0'))),previous);
 assert.deepEqual(seven.map((_,i)=>registry.migratePreviousRankSelection('KG-'+String(i+1).padStart(2,'0'),1)),seven);
 for(const id of canon.REGISTRY.KG)assert.equal(registry.migratePreviousRankSelection(id,2),id);
 assert.deepEqual(canon.REGISTRY.KG.map(id=>registry.rankStyleId(id)),['KG-01','KG-02','KG-04','KG-09','KG-10','KG-11']);
 assert.equal(registry.normalizeInterfaceVariant('KG','KG-07'),'KG-01');
 assert.equal(registry.migratePreviousRankSelection('toString'),'KG-01');
 const css=fs.readFileSync(path.join(root,'src/styles/globals.css'),'utf8');
 assert.match(css,/\.efhc-ranks-shell\[data-kg\]\[data-canon-template\] :is\(\.efhc-game-hero,\.efhc-ranks-me-card,\.efhc-ranks-leaderboard-layout,\.efhc-rank-card,\.efhc-rank-row,\[data-user-feedback-kind\]\)\s*\{\s*border-width:1px!important;/);
 const square=css.match(/\.efhc-ranks-shell\[data-kg="KG-10"\]\[data-canon-template\],\s*\.efhc-ranks-shell\[data-kg="KG-10"\]\[data-canon-template\] :is\(([^)]+)\)\s*\{\s*border-radius:0!important;/);
 assert.ok(square,'selection 5 must be square across every content frame');
 assert.deepEqual(square[1].split(','),['.efhc-game-hero','.efhc-game-stats','.efhc-game-stat','.efhc-ranks-me-card','.efhc-ranks-leaderboard-layout','.efhc-rank-card','.efhc-rank-row','[data-user-feedback-kind]']);
});

test('OWNER-added Panels and Tasks layouts keep existing identities and independent physical styles',()=>{
 assert.deepEqual(json(registry.INTERFACE_VARIANT_REGISTRY.PH),['PH-01','PH-02','PH-03','PH-04','PH-05','PH-06','PH-07','PH-08','PH-24']);
 assert.deepEqual(json(registry.INTERFACE_VARIANT_REGISTRY.TG),['TG-01','TG-02','TG-03','TG-24']);
 assert.deepEqual(json(registry.INTERFACE_VARIANT_REGISTRY.RG),['RG-01','RG-24']);
 for(const [group,id,physical] of [['PH','PH-07','PH-21'],['PH','PH-08','PH-22'],['TG','TG-02','TG-21'],['TG','TG-03','TG-22']]){
  assert.equal(registry.normalizeInterfaceVariants({[group]:id})[group],id);
  assert.equal(registry.resolveInterfaceVariantStyle(group,id),physical);
 }
 assert.equal(registry.normalizeInterfaceVariants({TG:'TG-04'}).TG,'TG-01');
 for(let slot=2;slot<=13;slot++){
  const saved='RG-'+String(slot).padStart(2,'0');
  assert.equal(registry.normalizeInterfaceVariants({RG:saved}).RG,'RG-01');
  assert.equal(registry.resolveInterfaceVariantStyle('RG',saved),'RG-01');
 }
 assert.ok(registry.INTERFACE_VARIANT_REGISTRY.RP.length>1,'Referral progress is separate from the page template');
});


test('OWNER square preset is optional on all palettes and CT02 restores the independent choices',()=>{
 const original={...registry.DEFAULT_INTERFACE_VARIANTS,PH:'PH-07',BN:'BN-04',FQ:'FQ-02',TG:'TG-03'};
 const active=registry.applySquareThemePreset(original,null,'CT-03','CT-02');
 for(const [group,id] of Object.entries(registry.SQUARE_INTERFACE_VARIANTS)){
  assert.equal(active.variants[group],id);
  assert.equal(active.restore[group],original[group]);
  assert.ok(registry.getInterfaceVariantSelectionOrder(group).includes(id));
  assert.equal(registry.normalizeInterfaceVariant(group,id),id);
 }
 assert.equal(active.variants.PB,original.PB);
 assert.equal(active.variants.AM,original.AM);
 const manual={...active.variants,PH:'PH-08'};
 const same=registry.applySquareThemePreset(manual,active.restore,'CT-02','CT-02');
 assert.equal(same.variants.PH,'PH-08');
 const restored=registry.applySquareThemePreset(manual,active.restore,'CT-02','CT-07');
 assert.deepEqual(restored.variants,original);assert.equal(restored.restore,null);
 assert.equal(registry.squarePageGroup('/referrals/my'),'RM');
 assert.equal(active.variants.PT,'PT-04');assert.equal(active.variants.RT,'RT-04');
 assert.deepEqual(registry.getRouteInterfaceGroups('/referrals/my'),['HS','RT','RM','BN']);
 const migratedRestore={...active.restore};delete migratedRestore.PT;delete migratedRestore.RT;
 const migrated=registry.applySquareThemePreset({...active.variants,PT:'PT-05',RT:'RT-02'},migratedRestore,'CT-02','CT-02');
 assert.equal(migrated.variants.PT,'PT-04');assert.equal(migrated.variants.RT,'RT-04');
 assert.equal(migrated.restore.PT,'PT-05');assert.equal(migrated.restore.RT,'RT-02');
 for(let i=1;i<=5;i++){const n=String(i).padStart(2,'0');assert.equal(registry.resolveInterfaceVariantStyle('RT','RT-'+n),registry.resolveInterfaceVariantStyle('PT','PT-'+n));}
 assert.equal(registry.squarePageGroup('/referrals/active'),'RA');
 assert.equal(registry.squarePageGroup('/referrals/inactive'),'RI');
 assert.equal(registry.squarePageGroup('/support'),'SU');
 assert.equal(registry.squarePageGroup('/admin'),undefined);
 assert.equal(registry.squarePageGroup('/shop'),undefined);
});


test("OWNER Withdraw uses normal, square and additional row presentation, retiring four old choices",()=>{
 assert.deepEqual(json(registry.INTERFACE_VARIANT_REGISTRY.WD),["WD-01","WD-24","WD-25"]);
 assert.equal(registry.getInterfaceVariantAuthoredSlotCount("WD"),3);
 assert.equal(registry.resolveInterfaceVariantStyle("WD","WD-24"),"WD-01");
 assert.equal(registry.isSquareInterfaceVariant("WD","WD-24"),true);
 assert.equal(registry.resolveInterfaceVariantStyle("WD","WD-25"),"WD-21");
 assert.equal(registry.isSquareInterfaceVariant("WD","WD-25"),false);
 for(const retired of ["WD-02","WD-03","WD-04","WD-05","WD-06","WD-10","WD-13"])assert.equal(registry.normalizeInterfaceVariant("WD",retired),"WD-01");
});


test("OWNER Profile retains original and square templates plus six review candidates",()=>{
 const variants=["PM-01","PM-02","PM-03","PM-08","PM-09","PM-06","PM-07","PM-24"];
 assert.deepEqual(json(registry.INTERFACE_VARIANT_REGISTRY.PM),variants);
 assert.equal(registry.getInterfaceVariantAuthoredSlotCount("PM"),8);
 for(const variant of variants){
  assert.equal(registry.normalizeInterfaceVariant("PM",variant),variant);
  assert.equal(registry.resolveInterfaceVariantStyle("PM",variant),"PM-01");
  assert.equal(registry.isSquareInterfaceVariant("PM",variant),variant==="PM-24");
 }
 for(const retired of ["PM-04","PM-05","PM-10","PM-11","PM-12","PM-13"])assert.equal(registry.normalizeInterfaceVariant("PM",retired),"PM-01");
});
