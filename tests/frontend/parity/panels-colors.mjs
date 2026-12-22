import {localPagesBase} from './pages-base.mjs';
import {settingsStorageKey,userCacheStorageKey} from './storage-contract.mjs';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
const {chromium}=createRequire(process.env.EFHC_BROWSER_TOOLS||new URL('../../../frontend/package.json',import.meta.url))('playwright-core');
const base=localPagesBase(),canon=JSON.parse(await fs.readFile(new URL('./source-interface-contract.json',import.meta.url)));
const baseline=JSON.parse(await fs.readFile(new URL('./panels-material.json',import.meta.url)));
const directory=process.env.EFHC_PARITY_ARTIFACTS||'/tmp/efhc-panels-colors';await fs.mkdir(directory,{recursive:true});
const capture=process.env.EFHC_PARITY_MATERIAL_CAPTURE==='1';
const fixedPA=process.env.EFHC_PARITY_MATERIAL_FIXED_PA==='1';
assert.ok(!fixedPA||capture,'Fixed PA capture must be independent trusted source measurement');
const sourceCommit=process.env.EFHC_PARITY_MATERIAL_SOURCE_COMMIT||'';
const currentBaselinePath=process.env.EFHC_PARITY_MATERIAL_BASELINE;
const currentBaseline=currentBaselinePath?JSON.parse(await fs.readFile(currentBaselinePath,'utf8')):null;
if(capture||currentBaseline){
 assert.match(sourceCommit,/^[a-f0-9]{40}$/,'Exact trusted base revision required');
 if(currentBaseline){
  assert.equal(currentBaseline.source_commit,sourceCommit,'Current-main reference revision mismatch');
  assert.equal(currentBaseline.cases.length,60,'Complete current-main PH/PA matrix required');
  assert.deepEqual(currentBaseline.errors,[],'Current-main reference has browser errors');
  assert.equal(new Set(currentBaseline.cases.map(c=>[c.ct,c.ph,c.pa].join('/'))).size,60,'Reference cases must be unique');
 }
}

// Current OWNER canon: the active nine PH and six PA variants share the
// #000 + 5% CT plane; the dated material capture remains historical evidence.
// Do not infer desired current colors by copying the candidate's own styles.
if(!capture&&!currentBaseline){
 const currentBrowser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/chromium',args:['--no-sandbox','--disable-dev-shm-usage']});
 const actualCases=[],failures=[],pageErrors=[];
 const ctx=await currentBrowser.newContext({viewport:{width:390,height:844},serviceWorkers:'block'});
 const currentPage=await ctx.newPage();
 await ctx.route('**/*',r=>new URL(r.request().url()).origin===new URL(base).origin?r.continue():r.abort());
 currentPage.on('pageerror',e=>pageErrors.push(e.message));
 await currentPage.addInitScript(({settingsKey,cacheKey})=>{if(!window.name)return;const value=JSON.parse(window.name);value.settings_owner=JSON.parse(sessionStorage.getItem(cacheKey)||'null')?.owner??null;const json=JSON.stringify(value);sessionStorage.setItem(settingsKey,json);localStorage.setItem(settingsKey,json)},{settingsKey:settingsStorageKey,cacheKey:userCacheStorageKey});
 try{
  await currentPage.goto(base+'panels/');
  assert.equal(canon.DEFAULTS.PA,'PA-05','OWNER changed activation default by swapping slots 1 and 5');
  assert.equal(canon.REGISTRY.PA[4],'PA-01','old PA retains stable identity');
  for(const theme of canon.COLOR_THEME_CATALOG)for(let slot=0;slot<Math.max(canon.REGISTRY.PH.length,canon.REGISTRY.PA.length);slot++){
   const ph=canon.REGISTRY.PH[slot%canon.REGISTRY.PH.length],pa=canon.REGISTRY.PA[slot%canon.REGISTRY.PA.length];
   const key=[theme.id,ph,pa].join('/');
   try{
    const settings={lang:'ru',interface_settings_version:4,color_theme_id:theme.id,interface_variants:{...canon.DEFAULTS,PH:ph,PA:pa},square_theme_restore:theme.id==='CT-02'?{...canon.DEFAULTS}:null,music_enabled:false};
    await currentPage.evaluate(s=>{window.name=JSON.stringify(s)},settings);
    await currentPage.reload({waitUntil:'domcontentloaded'});
    const expected={ct:theme.id,ph:canon.SOURCE_STYLE.PH[ph]||ph,pa:canon.SOURCE_STYLE.PA[pa]||pa,square:ph==='PH-24'};
    await currentPage.waitForFunction(x=>{const h=document.querySelector('[data-panels-hero-source]'),p=document.querySelector('.efhc-panels-activation-card'),s=document.querySelector('.efhc-independent-shell');return h?.dataset.ph===x.ph&&p?.dataset.pa===x.pa&&s?.dataset.colorThemeId===x.ct},expected,{timeout:8000});
    const result=await currentPage.evaluate(({accent})=>{
     const hero=document.querySelector('[data-panels-hero-source]'),activation=document.querySelector('.efhc-panels-activation-card'),button=activation.querySelector('[data-panel-activation-cta]');
     const sample=document.createElement('span');sample.style.position='absolute';sample.style.visibility='hidden';sample.style.backgroundColor='color-mix(in srgb,#000000 95%, '+accent+' 5%)';document.body.append(sample);
     const desired=getComputedStyle(sample).backgroundColor;sample.remove();
     const material=e=>({bg:getComputedStyle(e).backgroundColor,image:getComputedStyle(e).backgroundImage,radius:getComputedStyle(e).borderRadius});const r=button.getBoundingClientRect(),p=activation.getBoundingClientRect();
     return {ct:document.querySelector('.efhc-independent-shell').dataset.colorThemeId,ph:hero.dataset.ph,pa:activation.dataset.pa,square:document.documentElement.dataset.userSquarePage==='true',accent:getComputedStyle(document.documentElement).getPropertyValue('--efhc-ct-accent').trim(),desired,hero:material(hero),activation:material(activation),cta:material(button),geometry:{height:r.height,inside:r.left>=p.left-1&&r.right<=p.right+1},opacity:getComputedStyle(button).opacity};
    },{accent:theme.accent});
    assert.deepEqual({ct:result.ct,ph:result.ph,pa:result.pa,square:result.square},expected,key+' physical identity');
    assert.equal(result.accent.toUpperCase(),theme.accent.toUpperCase(),key+' palette');
    for(const role of ['hero','activation','cta']){assert.equal(result[role].bg,result.desired,key+' '+role+' #000+5%');assert.equal(result[role].image,'none',key+' '+role+' no foreign overlay')}
    if(expected.square)assert.equal(result.hero.radius,'0px',key+' square external frame');
    assert.ok(result.geometry.height>=39&&result.geometry.inside&&result.opacity==='1',key+' CTA geometry');
    actualCases.push({key,...result});
   }catch(error){failures.push({key,error:error.message});if(failures.length===1)await currentPage.screenshot({path:path.join(directory,'current-panels-failure.png'),fullPage:true});}
  }
  assert.equal(actualCases.length+failures.length,canon.COLOR_THEME_CATALOG.length*Math.max(canon.REGISTRY.PH.length,canon.REGISTRY.PA.length),'current complete pairing coverage');
  assert.deepEqual(pageErrors,[],'no page runtime errors');
  assert.deepEqual(failures,[],'active CT/PH/PA material and geometry');
  console.log('PANELS_CURRENT_OWNER_CANON=PASS '+actualCases.length+' cases');
 }finally{await fs.writeFile(path.join(directory,'panels-current-canon.json'),JSON.stringify({source_commit:process.env.GITHUB_SHA||null,cases:actualCases,failures,pageErrors,historical_baseline_commit:baseline.baseline_commit},null,2));await currentBrowser.close();}
 process.exit(0);
}

const historicalDrift=[];
const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/chromium',args:['--no-sandbox','--disable-dev-shm-usage']});
const page=await browser.newPage({viewport:{width:390,height:844}}),results=[],errors=[];
await page.route('**/*',r=>new URL(r.request().url()).origin===new URL(base).origin?r.continue():r.abort());
page.on('pageerror',e=>errors.push(e.message));
await page.addInitScript(defaults=>{localStorage.setItem('EFHC_USER_SETTINGS_V1',JSON.stringify({lang:'ru',interface_settings_version:4,color_theme_id:'CT-01',interface_variants:{...defaults,PH:'PH-01',PA:'PA-01'},music_enabled:false}));},canon.DEFAULTS);
// Chromium serializes gradient alpha through 8-bit channels (e.g. .135 → .133).
const normalized=s=>s.replace(/rgba\((\d+), (\d+), (\d+), ([\d.]+)\)/g,(_,r,g,b,a)=>`rgba(${r}, ${g}, ${b}, ${Math.round(Number(a)*255)})`);
async function advance(group){await page.mouse.move(12,12);await page.locator('.efhc-interface-customization-button').click();await page.locator(`[data-interface-variant-group="${group}"]`).press('ArrowRight');await page.locator('.efhc-interface-customization-button').click();await page.waitForTimeout(400);}
try{
 await page.goto(base+'panels/');await page.waitForSelector('[data-panel-activation-cta]');await page.waitForTimeout(1000);
 for(let ct=0;ct<10;ct++){
  for(let slot=0;slot<6;slot++){
   const actual=await page.evaluate(fields=>{
    const shell=document.querySelector('.efhc-independent-shell'),hero=document.querySelector('[data-panels-hero-source]'),card=document.querySelector('.efhc-panels-activation-card'),button=card.querySelector('[data-panel-activation-cta]');
    const styles=e=>Object.fromEntries(fields.map(k=>[k,getComputedStyle(e)[k]]));
    const s=getComputedStyle(button),rgb=getComputedStyle(shell).getPropertyValue('--efhc-ct-accent-rgb').split(',').map(Number);
    const rect=button.getBoundingClientRect(),parent=card.getBoundingClientRect();
    return {ct:shell.dataset.colorThemeId,ph:hero.dataset.ph,pa:card.dataset.pa,rgb,hero:styles(hero),activation:styles(card),button:{bg:s.backgroundColor,image:s.backgroundImage,border:s.borderTopColor,color:s.color,shadow:s.boxShadow,opacity:s.opacity},geometry:{height:rect.height,inside:rect.x>=parent.x&&rect.right<=parent.right+1},tier:[...document.querySelectorAll('.efhc-panels-generation-tier,.efhc-panels-generation-tier_dot')].map(e=>({dot:e.classList.contains('efhc-panels-generation-tier_dot'),shadow:getComputedStyle(e).boxShadow}))};
   },Object.keys(baseline.cases[0].hero));
   const expectedCT=canon.COLOR_THEME_CATALOG[ct].id;
   const expectedPH=canon.SOURCE_STYLE.PH[canon.REGISTRY.PH[slot]]||canon.REGISTRY.PH[slot];
   const paSelection=fixedPA?canon.DEFAULTS.PA:canon.REGISTRY.PA[slot];
   const expectedPA=canon.SOURCE_STYLE.PA[paSelection]||paSelection;
   assert.deepEqual([actual.ct,actual.ph,actual.pa],[expectedCT,expectedPH,expectedPA],'exact captured selection tuple');
   const previous=baseline.cases.find(x=>x.ct===actual.ct&&x.ph===actual.ph&&x.pa===actual.pa);
   if(fixedPA){results.push(actual);await advance('PH');continue;}
   assert.ok(previous,'physical template identity');
   const expectedHero={...previous.hero};
   // Every bordered template uses the CT03 shadow of the same physical PH.
   // PH03 has no physical border and retains its single inset contour.
   if(actual.ph!=='PH-03')expectedHero.boxShadow='rgba(0, 0, 0, 0.26) 0px 14px 34px 0px';
   if(actual.ph==='PH-10'){
    expectedHero.backgroundImage='none';
    expectedHero.backgroundColor='rgba(10, 16, 28, 0.91)';
   }
   // Historical cycle-specific evidence is retained. For a refactor PR use
   // an independently rendered exact main revision (Q1062), not candidate-derived expectations.
   for(const [field,expected] of [['hero',expectedHero],['activation',previous.activation]]){
    try{assert.deepEqual(actual[field],expected)}catch{
     historicalDrift.push({ct:actual.ct,ph:actual.ph,pa:actual.pa,field,expected,actual:actual[field]});
    }
   }
   if(!capture){
    const donor=currentBaseline?.cases.find(x=>x.ct===actual.ct&&x.ph===actual.ph&&x.pa===actual.pa);
    if(currentBaseline)assert.ok(donor,'Exact current-main case missing');
    const approved={...(donor?.hero??expectedHero)};
    if(actual.ph!=='PH-03'){
     const violet=currentBaseline?.cases.find(x=>x.ct==='CT-03'&&x.ph===actual.ph&&x.pa===actual.pa);
     if(currentBaseline)assert.equal(violet?.hero.boxShadow,expectedHero.boxShadow,'Trusted CT03 elevation');
     approved.boxShadow=expectedHero.boxShadow;
     if(actual.ph==='PH-10'){
      for(const key of ['backgroundImage','backgroundColor']){
       if(currentBaseline)assert.equal(violet.hero[key],expectedHero[key],'Trusted PH-10 backing');
       approved[key]=expectedHero[key];
      }
     }
    }
    assert.deepEqual(actual.hero,approved,`${actual.ct}/${actual.ph} material parity`);
    assert.deepEqual(actual.activation,donor?.activation??previous.activation,`${actual.ct}/${actual.pa} activation material parity`);
   }
   if(!capture){
   const rgba=alpha=>`rgba(${actual.rgb.join(', ')}, ${alpha})`;
   const expected={bg:rgba(.065),image:'none',border:.42};
   assert.equal(normalized(actual.button.bg),normalized(expected.bg));assert.equal(normalized(actual.button.image),normalized(expected.image));assert.equal(normalized(actual.button.border),normalized(rgba(expected.border)));
   assert.equal(actual.button.opacity,'1','only the background was made transparent');assert.ok(actual.geometry.height>=39&&actual.geometry.inside,'CTA geometry and tap area');
   assert.ok(normalized(actual.button.shadow).includes(normalized(rgba(.09))),'CT03 CTA shadow construction is preserved in every CT');
   for(const tier of actual.tier)assert.ok(normalized(tier.shadow).includes(normalized(rgba(tier.dot ? .9 : .09))),'existing colored tier glow reduced 10%');
   }
   results.push(actual);
   if(slot===0&&['CT-01','CT-03','CT-10'].includes(actual.ct))await page.screenshot({path:path.join(directory,`panels-${actual.ct}.png`),fullPage:true});
   await advance('PA');await advance('PH');
  }
  // Historical source capture retains the six approved PH/PA pairs. New row layouts are measured separately.
  for(let extra=6;extra<canon.REGISTRY.PH.length;extra++)await advance('PH');
  await page.mouse.move(12,12);await page.locator('.efhc-interface-customization-button').click();await page.locator('[data-color-theme-control="true"]').click();await page.locator('.efhc-interface-customization-button').click();await page.waitForTimeout(400);
 }
 assert.equal(results.length,60);assert.equal(new Set(results.map(c=>[c.ct,c.ph,c.pa].join('/'))).size,60);assert.equal(errors.length,0,errors.join('\n'));console.log(capture?'PANELS_CURRENT_MAIN_CAPTURE=PASS 60 complete cases':'PANELS_COLORS=PASS 60 physical PH/PA × CT cases; current material and CTA contract verified');
}catch(error){await page.screenshot({path:path.join(directory,'panels-colors-failure.png'),fullPage:true});throw error;}
finally{await fs.writeFile(path.join(directory,'panels-colors.json'),JSON.stringify({source_commit:capture?sourceCommit:(process.env.GITHUB_SHA||null),capture_mode:fixedPA?'fixed-default-pa':'paired-ph-pa',reference_commit:currentBaseline?sourceCommit:null,cases:results,results,errors,historical_baseline_commit:baseline.baseline_commit,historicalDrift},null,2));await browser.close();}
