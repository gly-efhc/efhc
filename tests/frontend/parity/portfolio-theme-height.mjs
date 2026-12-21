import assert from 'node:assert/strict';
import fs from 'node:fs/promises';

// OWNER C30: current CT04–10 are the reference. No HTML fixture or redesign.
const physicalCards=['PC-01','PC-02','PC-03','PC-04','PC-05','PC-06','PC-08','PC-09','PC-10'];
const colorId=n=>'CT-'+String(n).padStart(2,'0');
function readCards(){
 const read=e=>{
  const s=getComputedStyle(e),r=e.getBoundingClientRect();
  return {width:r.width,height:r.height,padding:s.padding,borderWidth:s.borderWidth,borderRadius:s.borderRadius,
   fontFamily:s.fontFamily,fontSize:s.fontSize,fontWeight:s.fontWeight,letterSpacing:s.letterSpacing,
   margin:s.margin,gap:s.gap,display:s.display,columns:s.gridTemplateColumns};
 };
 return [...document.querySelectorAll('.efhc-panel-tile')].slice(0,3).map(e=>({
  identity:e.dataset.panelIdentity,frame:read(e),
  contents:[e.querySelector('.efhc-panel-tile_head'),e.querySelector('.efhc-panel-tile_dates'),e.querySelector('.efhc-panel-tile_stats'),
   ...e.querySelectorAll('.efhc-panel-tile_dates .font-semibold,.efhc-panel-tile_stats .font-semibold')].map(read),
 }));
}
async function expectColor(page,id){
 // React events still run while the page clock is paused. Poll from Node so
 // reading geometry does not advance a live countdown across a wrapping digit.
 for(let attempt=0;attempt<50;attempt++){
  if(await page.evaluate(id=>document.documentElement.dataset.colorThemeId===id,id))return;
  await new Promise(resolve=>setTimeout(resolve,10));
 }
 throw Error('Color selection did not settle: '+id);
}

export async function verifyPortfolioThemeHeights(parentPage,{base,artifacts,widths=[320,390,1440]}={}){
 // The preceding owner-isolation scenarios deliberately select accounts with
 // no panels. Use an independent normal DEMO context with its populated account.
 const context=await parentPage.context().browser().newContext(),page=await context.newPage(),results=[],errors=[];
 page.setDefaultTimeout(15000);page.on('pageerror',error=>errors.push(error.message));
 await context.route('**/*',async route=>{
  if(new URL(route.request().url()).origin!==new URL(base).origin)return route.abort();
  return new URL(base).protocol==='https:'?route.fulfill({response:await route.fetch({maxRedirects:0})}):route.continue();
 });
 const settingsKey='EFHC_USER_SETTINGS_V1';
 await context.addInitScript(key=>{
  if(!localStorage.getItem(key))localStorage.setItem(key,JSON.stringify({
   interface_settings_version:4,lang:'ru',color_theme_id:'CT-01',interface_variants:{PC:'PC-01',PT:'PT-01'},music_enabled:false,
  }));
 },settingsKey);
 await page.clock.install({time:new Date()});
 try{
  for(const width of widths){
   await page.setViewportSize({width,height:844});
   await page.goto(base+'panels/portfolio/',{waitUntil:'domcontentloaded'});
   await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:30000});
   for(const tab of ['active','archive']){
    await page.locator(`[data-panels-tab-button="${tab}"]`).click();
    await page.locator(`[data-panels-list="${tab}"] .efhc-panel-activ-status[data-active="${tab==='active'}"]`).first().waitFor({state:'visible',timeout:30000});
    await page.mouse.move(12,12);await page.locator('.efhc-interface-customization-button').click();
    await page.clock.pauseAt(new Date(await page.evaluate(()=>Date.now()+200)));
    const surface=page.locator('[data-interface-variant-group="PC"]');
    for(const physical of physicalCards){
     assert.equal(await surface.getAttribute('data-pc'),physical,'color change must preserve the independent card design');
     const colors=[];
     for(let color=1;color<=10;color++){
      await expectColor(page,colorId(color));
      const entry={width,tab,physical,color:colorId(color),cards:await page.evaluate(readCards)};
      assert.equal(entry.cards.length,3,'measure actual populated cards');colors.push(entry);results.push(entry);
      // Invoke the actual globe's click handler without advancing the clock.
      await page.locator('[data-color-theme-control="true"]').evaluate(element=>element.click());
     }
     const reference=colors[3];
     for(const actual of colors)assert.deepEqual(actual.cards,reference.cards,
      `${width}px/${tab}/${physical}/${actual.color}: frame geometry and existing font/padding/grid must match CT04`);
     await surface.press('ArrowRight');
    }
    await page.clock.resume();await page.locator('.efhc-interface-customization-button').click();
   }
  }
  assert.deepEqual(errors,[],'no rendering or hydration errors in the independent context');
  return results;
 }finally{
  if(artifacts){await fs.mkdir(artifacts,{recursive:true});await fs.writeFile(artifacts+'/portfolio-theme-height.json',JSON.stringify({reference:'current React CT04–10',results,errors},null,2));}
  await context.unrouteAll({behavior:'ignoreErrors'});await context.close();
 }
}

// Default Pages verification: keep the targeted rule separate from the optional theme matrix.
export async function verifyPortfolioOneLine(parentPage, base) {
  const oneLineResults=[];
  const cacheSource=await fs.readFile(new URL('../../../frontend/src/lib/userDataCache.ts',import.meta.url),'utf8');
  const cacheKey=/const KEY = "([^"]+)"/.exec(cacheSource)?.[1];
  assert.ok(cacheKey,'Use the owner display cache storage key');
  const settingsSource=await fs.readFile(new URL('../../../frontend/src/lib/settings.ts',import.meta.url),'utf8');
  const settingsKey=/const KEY = "([^"]+)"/.exec(settingsSource)?.[1];
  assert.ok(settingsKey,'Use the canonical settings storage key');
  for (const language of ['ru','fil','de','th']) {
    const context=await parentPage.context().browser().newContext();
    await context.route('**/*',async route=>{
      if(new URL(route.request().url()).origin!==new URL(base).origin)return route.abort();
      return new URL(base).protocol==='https:'?route.fulfill({response:await route.fetch({maxRedirects:0})}):route.continue();
    });
    const page=await context.newPage();
    try {
    await context.addInitScript(({lang,cacheKey,settingsKey})=>{
      const owner='0000000042';
      const settings={
        interface_settings_version:4,lang,color_theme_id:'CT-03',
        interface_variants:{PC:'PC-02',PT:'PT-01'},music_enabled:false,
      };
      localStorage.setItem('EFHC_DEVICE_VIEW_PREFERENCES',JSON.stringify(settings));
      const scoped=JSON.stringify({...settings,settings_owner:owner});
      sessionStorage.setItem(settingsKey,scoped);
      localStorage.setItem(settingsKey+':'+owner,scoped);
      // Pages CI is static: render the real route with synthetic read-only records.
      const now=Date.now(), day=86400000;
      const started=new Date(now-4*day).toISOString();
      const activeUntil=new Date(now+176*day+39345000).toISOString();
      const archivedAt=new Date(now-day).toISOString();
      const entries=['active','archive'].map((tab,index)=>({
        key:['panels',owner,'list',tab,'oldest'],
        data:{pages:[{items:[{
          id:String(index+1),public_id:index===0?'PNL-00000021':'PNL-00000022',
          activated_at:started,expires_at:index===0?activeUntil:archivedAt,
          remaining_seconds:index===0?15245745:0,
          base_gen_per_sec:'0.00000000',generated_kwh:'2.26377292',is_active:index===0,
        }],next_cursor:null,server_now_utc:new Date(now).toISOString()}],pageParams:[null]},
        updatedAt:now,
      }));
      sessionStorage.setItem('efhc:resolved-display-owner',JSON.stringify({global_id:owner,principal:'browser'}));
      const cache=JSON.stringify({owner,entries});
      sessionStorage.setItem(cacheKey,cache);
      localStorage.setItem(cacheKey+':'+owner,cache);
    },{lang:language,cacheKey,settingsKey});
    await page.goto(base+'panels/portfolio/',{waitUntil:'domcontentloaded'});
    await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:15000});
    try {
      await page.waitForFunction(lang=>document.documentElement.lang===lang,language,{timeout:12000});
    } catch (cause) {
      throw new Error('Portfolio locale '+language+' not applied; actual '+await page.locator('html').getAttribute('lang'),{cause});
    }
    for (const width of [320,390,768]) {
      await page.setViewportSize({width,height:844});
      for (const tab of ['active','archive']) {
        await page.locator(`[data-panels-tab-button="${tab}"]`).click();
        const card=page.locator(`[data-panel-card="${tab}"]`).first();
        await card.waitFor({state:'visible'});
        const fields=['activated-at','deactivated-at','remaining-countdown'];
        assert.equal(await page.locator('.efhc-panels-hint-row > div:first-child')
          .evaluate(el=>getComputedStyle(el).textAlign),tab==='active'?'left':'justify');
        await page.waitForFunction(({tab,fields})=>{
          const card=document.querySelector(`[data-panel-card="${tab}"]`);
          return card && fields.every(key=>{
            const field=card.querySelector(`[data-panel-card-field="${key}"]`);
            const node=field?.querySelector('[data-portfolio-fit]:last-child');
            const text=node?.querySelector('[data-portfolio-fit-text]');
            if (!text?.textContent?.trim()) return false;
            const r=text.getBoundingClientRect(), bounds=field.getBoundingClientRect(), s=getComputedStyle(field);
            return getComputedStyle(text).whiteSpace==='nowrap' &&
              r.left>=bounds.left+parseFloat(s.paddingLeft)-1 &&
              r.right<=bounds.right-parseFloat(s.paddingRight)+1;
          });
        },{tab,fields},{timeout:10000});
        for (const field of fields.slice(0,2)) {
          assert.match(await card.locator(`[data-panel-card-field="${field}"] [data-portfolio-fit]:last-child [data-portfolio-fit-text]`).innerText(),
            /^\d{2}\.\d{2}\.\d{4}, \d{2}:\d{2}:\d{2} UTC$/);
        }
        oneLineResults.push({language,width,tab});
      }
    }
    } finally { await context.close(); }
  }
  assert.equal(oneLineResults.length,24);
  console.log('PORTFOLIO_ONE_LINE_VALUES_PASS',JSON.stringify(oneLineResults));
}
