/**
 * Mandatory Pages smoke against the actual server-rendered React static export.
 *
 * No browser finance fixtures or obsolete browser scenario store. Intercept external
 * traffic to emulate unavailable DEMO API. Page structure and navigation must
 * remain visible while requests fail. Historical visual parity checks are kept
 * available under EFHC_PERSISTENCE_FULL=1, not silently deleted.
 */
import {localPagesBase} from './pages-base.mjs';
import {verifyPortfolioThemeHeights,verifyPortfolioOneLine} from './portfolio-theme-height.mjs';
import {verifyHeaderMaterials} from './header-material.mjs';
import {verifyStaticPages,staticRoutes} from './static-pages.mjs';
import {verifyTasksData} from './tasks-data.mjs';
import {verifyFrameThickness,verifyVisibleHeroFrames} from './frame-thickness.mjs';
import {verifyColorThemePages} from './color-theme-pages.mjs';
import {verifyDesignTokenPilot} from './design-token-pilot.mjs';
import {verifyUserNoticeDialogs} from './user-notice-dialogs.mjs';
import {verifyOfficialWalletViewport} from './tonconnect-viewport.mjs';
import {verifyAdaptivePanelContents} from './theme-found-controls.mjs';
import {settingsStorageKey} from './storage-contract.mjs';
import {verifyProfileTemplateLayouts,verifyProfileTemplateActions,verifyProfileSquareControls,verifyBalanceSquareControls} from './profile-templates.mjs';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {createRequire} from 'node:module';
import {execFileSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
const {chromium}=createRequire(process.env.EFHC_BROWSER_TOOLS||new URL('../../../frontend/package.json',import.meta.url))('playwright-core');
const base=localPagesBase();
const dir=process.env.EFHC_PARITY_ARTIFACTS||'/tmp/efhc-persistence-artifacts';
await fs.mkdir(dir,{recursive:true});
const browser=await chromium.launch({executablePath:process.env.CHROME_BIN||'/usr/bin/chromium',args:['--no-sandbox','--disable-dev-shm-usage']});
const context=await browser.newContext({viewport:{width:390,height:844}});
const page=await context.newPage();
page.setDefaultTimeout(12000);
const ownOrigin=new URL(base).origin;
await context.route('**/*',route=>{
  const url=route.request().url();
  return new URL(url).origin===ownOrigin ? route.continue() : route.abort();
});
const errors=[],results=[];
page.on('pageerror',error=>errors.push({url:page.url(),message:error.message}));
async function check(name,fn){
  if(process.env.EFHC_PERSISTENCE_FOCUS&&!name.includes(process.env.EFHC_PERSISTENCE_FOCUS))return;
  try{await fn();results.push({name,status:'PASS'});console.log('PASS '+name);}
  catch(error){
    results.push({name,status:'FAIL',error:String(error?.message||error)});
    console.error('FAIL '+name+': '+String(error?.message||error),JSON.stringify({actual:error?.actual,expected:error?.expected,url:page.url()}));
    await page.screenshot({path:dir+'/persistent-failure-'+results.length+'.png',fullPage:true}).catch(()=>undefined);
  }
}
async function visit(route=''){
  await page.goto(base+route,{waitUntil:'domcontentloaded',timeout:20000});
  await page.locator('body').waitFor({state:'visible'});
}
async function assertUserShell(){
  const main=page.locator('#efhc-main-content');
  await main.waitFor({state:'visible'});
  await page.locator('.efhc-game-nav').waitFor({state:'visible'});
  assert.equal(await page.locator('.efhc-game-nav button[data-nav-destination]').count(),6,'six fixed navigation destinations');
  assert.equal(await page.locator('.efhc-game-nav a[href]').count(),0,'no native link targets in internal dock');
  if (await page.locator('[data-public-surface="hub"]').count()) {
    assert.equal(await page.locator('[data-hub-link-slot-grid]').count(),1,'persistent authorized HUB grid');
  } else assert.ok((await main.innerText()).trim().length>10,'persistent page content');
  assert.ok(!/Application error|ZodError/.test(await page.locator('body').innerText()));
  assert.equal(await page.locator('[data-energy-state="loading"],[data-energy-state="recoverable-error"]').count(),0);
}
const userRoutes=['','panels/','exchange/','referrals/','tasks/','ranks/','hub/','web-profile/','faq/'];
try{
  await check('Tasks keeps its own interface after valid and malformed data arrive',async()=>{
    const cases=await verifyTasksData({base,artifacts:dir});
    assert.equal(cases.length,6);
  });
  await check('every static route retains controls through auth and API failures',async()=>{
    const matrix=await verifyStaticPages({base,artifacts:dir,widths:[390,1440],modes:['offline','slow','401','403','500','malformed']});
    assert.ok(!staticRoutes.includes('dev/neon'),'retired TEST route must not be exported');
    assert.equal(matrix.length,2*(staticRoutes.length+5*8),'full static route and failure-mode matrix');
  });
  for(const route of userRoutes)await check('offline keeps USER page '+(route||'home'),async()=>{
    await visit(route);
    await assertUserShell();
    if(!route){
      await page.locator('.efhc-energy-stage').waitFor({state:'visible'});
      assert.equal(await page.locator('[data-energy-chip]').count(),3);
      assert.equal(await page.locator('.efhc-energy-progress-track').count(),1);
    }
  });
  await check('Network notice stays below the header and rejects a stale offline hint',async()=>{
    const sample=await browser.newContext({viewport:{width:390,height:844},locale:'en-US',serviceWorkers:'block'});
    try {
      await sample.route('**/*',route=>new URL(route.request().url()).origin===ownOrigin?route.continue():route.abort());
      const profile=await sample.newPage();
      profile.setDefaultTimeout(10000);
      await profile.goto(base+'web-profile/',{waitUntil:'domcontentloaded',timeout:20000});
      const header=profile.locator('[data-canon-header="true"]');
      const notice=profile.locator('.efhc-network-status');
      await header.waitFor({state:'visible'});
      const proof=profile.waitForResponse(response=>new URL(response.url()).pathname.endsWith('/pwa-build.json'));
      await profile.evaluate(()=>{
        Object.defineProperty(navigator,'onLine',{configurable:true,get:()=>false});
        window.dispatchEvent(new Event('offline'));
      });
      assert.ok((await proof).ok(),'the app origin remains reachable with a stale browser flag');
      assert.equal(await notice.count(),0,'a reachable app must not show a false offline banner');
      await profile.evaluate(()=>{delete navigator.onLine;});
      await sample.setOffline(true);
      await profile.evaluate(()=>window.dispatchEvent(new Event('offline')));
      await notice.waitFor({state:'visible'});
      const boxes=await Promise.all([header.boundingBox(),notice.boundingBox()]);
      assert.ok(boxes[1].y>=boxes[0].y+boxes[0].height-1,'offline notice does not cover the header');
      assert.equal(await notice.evaluate(node=>getComputedStyle(node).position),'static');
      await profile.locator('[data-profile-settings-entry="interface-card"]').click();
      const settings=profile.locator('[data-modal-surface="profile-settings"]');
      await settings.locator('[data-pwa-clear-public-cache="true"]').click();
      await settings.locator('[data-pwa-reset-outcome="unavailable"]').waitFor({state:'visible'});
      await sample.setOffline(false);
      await profile.evaluate(()=>window.dispatchEvent(new Event('pageshow')));
      await notice.waitFor({state:'hidden'});
    } finally { await sample.close(); }
  });
  await check('OWNER eight Profile template layouts',()=>verifyProfileTemplateLayouts({browser,base,settingsKey:settingsStorageKey}));
  await check('OWNER Profile template selection and account actions',()=>verifyProfileTemplateActions({browser,base,settingsKey:settingsStorageKey}));
  await check('OWNER square Profile and Wallet controls',()=>verifyProfileSquareControls({browser,base,settingsKey:settingsStorageKey}));
  await check('OWNER square Balance controls and manual template retention',()=>verifyBalanceSquareControls({browser,base,settingsKey:settingsStorageKey}));
  await check('Profile settings opens before refresh and hides the country picker',async()=>{
    await visit('web-profile/');
    await page.locator('[data-profile-settings-entry="interface-card"]').waitFor({state:'visible'});
    await page.evaluate(()=>document.documentElement.style.setProperty('--tg-viewport-stable-height','40px'));
    try {
    await page.locator('[data-profile-settings-entry="interface-card"]').click();
    const dialog=page.locator('[data-modal-surface="profile-settings"]');
    await dialog.locator('[data-setting-row="reduce_motion"]').waitFor({state:'visible'});
    assert.equal(await dialog.locator('[data-country-trigger], [data-country-page]').count(),0);
    const body=await dialog.locator('.efhc-modal-body').evaluate(node=>({
      height:node.getBoundingClientRect().height, maxHeight:getComputedStyle(node).maxHeight,
    }));
    assert.ok(body.height>150, 'settings controls must be laid out immediately');
    assert.equal(body.maxHeight,'none','initial Telegram viewport must not cap the settings body');
    const controls=await dialog.locator('.standalone-settings-row').evaluateAll(rows=>rows.map(row=>{
      const {left, top, height}=row.getBoundingClientRect();
      const button=row.querySelector('button').getBoundingClientRect();
      const label=row.querySelector('span').getBoundingClientRect();
      return {left,top,height,buttonLeft:button.left,buttonRight:button.right,buttonCenter:button.top+button.height/2,labelCenter:label.top+label.height/2};
    }));
    assert.equal(controls.length,5,'four switches and cache reset share one rhythm');
    for(const [i,row] of controls.entries()){
      assert.ok(Math.abs(row.buttonCenter-row.labelCenter)<=1,'label and control must share a vertical midpoint');
      assert.ok(Math.abs(row.left-controls[0].left)<=1&&Math.abs(row.buttonLeft-controls[0].buttonLeft)<=1&&Math.abs(row.buttonRight-controls[0].buttonRight)<=1,'controls must use the same columns');
      if(i)assert.ok(Math.abs(row.top-controls[i-1].top-controls[0].height)<=1,'row spacing must be uniform');
    }
    await dialog.locator('.efhc-modal-close').click();
    await dialog.waitFor({state:'hidden'});
    } finally {
      await page.evaluate(()=>document.documentElement.style.removeProperty('--tg-viewport-stable-height'));
    }
  });
  await check('Portuguese language choices select both FAQ catalogs with country hidden',async()=>{
    const sample=await browser.newContext({viewport:{width:390,height:844},locale:'en-US',serviceWorkers:'block'});
    try {
      await sample.route('**/*',route=>new URL(route.request().url()).origin===ownOrigin?route.continue():route.abort());
      await sample.addInitScript(()=>localStorage.setItem('EFHC_DEVICE_VIEW_PREFERENCES',JSON.stringify({
        interface_settings_version:4,lang:'pt',color_theme_id:'CT-01'
      })));
      const profile=await sample.newPage();
      profile.setDefaultTimeout(12000);
      await profile.goto(base+'web-profile/',{waitUntil:'domcontentloaded',timeout:20000});
      await profile.locator('html[lang="pt-PT"]').waitFor({state:'attached'});
      await profile.locator('[data-profile-settings-entry="interface-card"]').click();
      const dialog=profile.locator('[data-modal-surface="profile-settings"]');
      await dialog.locator('.efhc-modal-title').filter({hasText:'Definições'}).waitFor({state:'visible'});
      const checkFaq = async catalogLocale => {
        await dialog.locator('.efhc-modal-close').click();
        const catalogResponse=profile.waitForResponse(response=>new URL(response.url()).pathname.endsWith('/faq/'+catalogLocale+'.json'));
        await profile.locator('[data-action="FAQ"]').click();
        const catalog=await (await catalogResponse).json();
        assert.equal(catalog.language,catalogLocale);
        const question=catalog.sections.find(section=>section.items.length).items[0].question;
        await profile.locator('.efhc-faq-search-zone input').fill(question);
        await profile.locator('.efhc-faq-search-results summary').filter({hasText:question}).first().waitFor({state:'visible'});
        await profile.goBack({waitUntil:'domcontentloaded'});
        await profile.locator('[data-profile-settings-entry="interface-card"]').click();
      };
      await checkFaq('pt');
      await dialog.locator('.efhc-modal-close').click();
      const trigger=profile.locator('#profilePage .source-profile-language-button');
      await trigger.click();
      const ptBR=profile.getByRole('option',{name:'Português (Brasil)',exact:true});
      const ptPT=profile.getByRole('option',{name:'Português (Portugal)',exact:true});
      await ptBR.waitFor({state:'visible'});
      await ptPT.waitFor({state:'visible'});
      await ptBR.click();
      await profile.locator('html[lang="pt-BR"]').waitFor({state:'attached'});
      await profile.locator('[data-profile-settings-entry="interface-card"]').click();
      await dialog.locator('.efhc-modal-title').filter({hasText:'Configurações'}).waitFor({state:'visible'});
      assert.equal(await dialog.locator('[data-country-trigger], [data-country-page]').count(),0);
      await checkFaq('pt-BR');
      await profile.reload({waitUntil:'domcontentloaded'});
      await profile.locator('html[lang="pt-BR"]').waitFor({state:'attached'});
      assert.match(await trigger.innerText(),/🇧🇷\s*Portugal/);
      assert.equal(await trigger.getAttribute('aria-description'),'Português (Brasil)');
    } finally {
      await sample.close();
    }
  });
  await check('External Shop keeps the approved Portuguese presentation variant',async()=>{
    const sample=await browser.newContext({viewport:{width:390,height:844},locale:'en-US',serviceWorkers:'block'});
    try {
      await sample.route('**/*',route=>new URL(route.request().url()).origin===ownOrigin?route.continue():route.abort());
      const shop=await sample.newPage();
      shop.setDefaultTimeout(12000);
      await shop.goto(base+'shop/?shopLocale=pt-BR',{waitUntil:'domcontentloaded',timeout:20000});
      await shop.locator('html[lang="pt-BR"]').waitFor({state:'attached'});
      const picker=shop.locator('[data-shop-language-picker]');
      await picker.waitFor({state:'visible'});
      await picker.getByRole('button').click();
      await picker.getByRole('option',{name:'Português (Portugal)',exact:true}).click();
      await shop.locator('html[lang="pt-PT"]').waitFor({state:'attached'});
      await shop.reload({waitUntil:'domcontentloaded'});
      await shop.locator('html[lang="pt-PT"]').waitFor({state:'attached'});
    } finally {
      await sample.close();
    }
  });
  await check('Profile Back label matches the live header labels in all ten CT',async()=>{
    await visit('web-profile/');
    await page.locator('#profilePage > .source-profile-topbar > button[data-app-navigation="back"]').waitFor({state:'visible'});
    await page.waitForLoadState('load');
    const rows=await page.evaluate(()=>{
      const page=document.querySelector('#profilePage');
      const shell=page.closest('.efhc-independent-shell');
      const header=page.querySelector(':scope > .source-profile-topbar');
      const back=header.querySelector(':scope > button[data-app-navigation="back"]');
      const title=header.querySelector(':scope > strong');
      const exit=header.querySelector('button[data-app-navigation="exit-profile"]');
      if(!shell||!back||!title||!exit)throw Error('Missing actual Profile header controls');
      const nodes=[document.documentElement,shell];
      const attrs=['data-color-theme-id','data-global-theme-id'];
      const original=nodes.map(node=>attrs.map(attr=>node.getAttribute(attr)));
      const color=node=>getComputedStyle(node).color;
      try {
        return Array.from({length:10},(_,i)=>{
          const legacy=String(i+1).padStart(2,'0');
          const theme='CT-'+legacy;
          for(const node of nodes){
            node.setAttribute(attrs[0],theme);
            node.setAttribute(attrs[1],legacy);
          }
          return {theme,back:color(back),title:color(title),exit:color(exit)};
        });
      } finally {
        nodes.forEach((node,i)=>attrs.forEach((attr,j)=>{
          if(original[i][j]===null)node.removeAttribute(attr);
          else node.setAttribute(attr,original[i][j]);
        }));
      }
    });
    await fs.writeFile(dir+'/profile-back-colors.json',JSON.stringify(rows,null,2));
    assert.equal(rows.length,10);
    for(const row of rows){
      assert.deepEqual([row.back,row.title],[row.exit,row.exit],row.theme+' Profile label colors: '+JSON.stringify(row));
    }
    console.log('PROFILE_BACK_COMPUTED_COLOR_PASS '+JSON.stringify(rows));
    await visit();
    const countdown=page.locator('[data-energy-range-center="remaining-to-next-level"]:not([aria-label="MAX"])');
    await countdown.waitFor({state:'visible'});
    await page.locator('.efhc-energy-stage [data-energy-value-safe="true"]').waitFor({state:'visible'});
    await page.locator('.efhc-energy-stage .efhc-energy-progress-track').waitFor({state:'visible'});
    assert.match((await countdown.innerText()).trim(), /[0-9]/,'countdown must render a numeric value');
    await page.waitForLoadState('load');
    const energy=await countdown.evaluate(node=>{
      const shell=node.closest('.efhc-independent-shell');
      const unit=node.querySelector('[data-energy-unit]');
      const total=node.closest('.efhc-energy-stage').querySelector('[data-energy-value-safe="true"]');
      if(!shell||!unit||!total)throw Error('Missing Energy total, countdown or unit');
      const nodes=[document.documentElement,shell];
      const attrs=['data-color-theme-id','data-global-theme-id'];
      const original=nodes.map(el=>attrs.map(attr=>el.getAttribute(attr)));
      try {
        return Array.from({length:10},(_,i)=>{
          const legacy=String(i+1).padStart(2,'0');
          const theme='CT-'+legacy;
          for(const el of nodes){
            el.setAttribute(attrs[0],theme);
            el.setAttribute(attrs[1],legacy);
          }
          return {theme,countdown:getComputedStyle(node).color,unit:getComputedStyle(unit).color,total:getComputedStyle(total).color};
        });
      } finally {
        nodes.forEach((el,i)=>attrs.forEach((attr,j)=>{
          if(original[i][j]===null)el.removeAttribute(attr);
          else el.setAttribute(attr,original[i][j]);
        }));
      }
    });
    await fs.writeFile(dir+'/energy-countdown-colors.json',JSON.stringify(energy,null,2));
    assert.equal(energy.length,rows.length);
    for(const [i,row] of energy.entries()){
      const expected=rows[i];
      assert.deepEqual([row.theme,row.countdown,row.unit,row.total],[expected.theme,expected.back,expected.back,expected.back],
        row.theme+' Energy total and countdown must match the Profile Back text color');
    }
    console.log('ENERGY_COUNTDOWN_PROFILE_COLOR_PASS '+JSON.stringify(energy));
    console.log('ENERGY_TOTAL_PROFILE_COLOR_PASS '+JSON.stringify(energy.map(({theme,total})=>({theme,total}))));
    // The reported defect is intermittent: exercise the real navigation and
    // sample visible text over the first second back on the Energy page.
    const shellNav=page.locator('.efhc-game-nav');
    const normalPath=pathname=>pathname.endsWith('/')?pathname.slice(0,-1):pathname;
    const rootPath=normalPath(new URL(base).pathname);
    const panelsHref=await shellNav.locator('a').evaluateAll(as=>as.map(a=>a.getAttribute('href'))
      .find(href=>href&&(href.endsWith('/panels/')||href.endsWith('/panels'))));
    assert.ok(panelsHref,'Panels navigation must exist');
    await shellNav.locator('a[href="'+panelsHref+'"]').click();
    await page.waitForURL(url=>normalPath(url.pathname)===rootPath+'/panels');
    await page.goBack();
    await page.waitForURL(url=>normalPath(url.pathname)===rootPath);
    await countdown.waitFor({state:'visible'});
    const visibleFrames=await countdown.evaluate(node=>new Promise(resolve=>{
      const start=performance.now();
      const samples=[];
      function take(now){
        const style=getComputedStyle(node);
        const rect=node.getBoundingClientRect();
        samples.push(node.isConnected&&rect.width>0&&rect.height>0&&style.visibility==='visible'
          &&style.opacity!=='0'&&/[0-9]/.test(node.textContent||''));
        if(now-start<1000)requestAnimationFrame(take);
        else resolve({frames:samples.length,alwaysVisible:samples.every(Boolean)});
      }
      requestAnimationFrame(take);
    }));
    assert.ok(visibleFrames.frames>1&&visibleFrames.alwaysVisible,JSON.stringify(visibleFrames));
    console.log('ENERGY_COUNTDOWN_RETURN_VISIBLE_PASS '+JSON.stringify(visibleFrames));


  });
  await check('FAQ approved level tables render in the real localized search',async()=>{
    const rows=[];
    for(const lang of ['ru','en','fil','nl']){
      const sample=await browser.newContext({viewport:{width:320,height:740},locale:'en-US',serviceWorkers:'block'});
      try {
        await sample.route('**/*',route=>new URL(route.request().url()).origin===ownOrigin?route.continue():route.abort());
        await sample.addInitScript(lang=>localStorage.setItem('EFHC_DEVICE_VIEW_PREFERENCES',JSON.stringify({
          interface_settings_version:4,lang,color_theme_id:'CT-01'
        })),lang);
        const faq=await sample.newPage();
        const response=await sample.request.get(base+'faq/'+lang+'.json');
        assert.ok(response.ok(),lang+' FAQ data');
        const data=await response.json();
        const entries=data.sections.flatMap(section=>section.items);
        assert.ok(entries.length>=204,lang+' minimum FAQ entries');
        assert.equal(new Set(entries.map(item=>item.id)).size,entries.length);
        assert.ok(!entries.some(item=>item.id==='14-08'));
        await faq.goto(base+'faq/',{waitUntil:'domcontentloaded',timeout:20000});
        for(const [id,size] of [['14-09',12],['11-16',6]]){
          const item=entries.find(item=>item.id===id);
          await faq.locator('.efhc-faq-search-zone input').fill(item.question);
          const headline=faq.locator('.efhc-faq-search-results summary').filter({hasText:item.question}).first();
          await headline.waitFor({state:'visible'});
          await headline.click();
          const table=headline.locator('..').locator('table.efhc-faq-level-table');
          await table.waitFor({state:'visible'});
          assert.equal(await table.locator('thead th[scope=col]').count(),3,lang+' '+id);
          assert.equal(await table.locator('tbody tr').count(),size,lang+' '+id);
          const dimensions=await table.evaluate(node=>{
            const viewport=document.documentElement.clientWidth;
            const wrapper=node.parentElement.getBoundingClientRect();
            return {wrapperInside:wrapper.left>=-1&&wrapper.right<=viewport+1,
              pageFits:document.documentElement.scrollWidth<=viewport+1};
          });
          assert.deepEqual(dimensions,{wrapperInside:true,pageFits:true},lang+' '+id);
          rows.push({lang,id,rows:size});
        }
      } finally {
        await sample.close();
      }
    }
    console.log('FAQ_LEVEL_TABLES_LIVE_RENDER_PASS '+JSON.stringify(rows));
  });
  await check('browser Back and Forward keep their final requested routes',async()=>{
    await visit();
    const destinations=await page.locator('.efhc-game-nav button[data-nav-destination]').evaluateAll(nodes=>nodes.map(node=>node.dataset.navDestination));
    const referrals=destinations.find(route=>route==='/referrals');
    const ranks=destinations.find(route=>route==='/ranks');
    assert.ok(referrals&&ranks);
    const destinationUrl=route=>new URL(route.slice(1)+'/',base).href;
    for(const destination of [referrals,ranks]){
      await page.locator(`.efhc-game-nav button[data-nav-destination="${destination}"]`).click();
      await page.waitForURL(destinationUrl(destination));
      await page.waitForTimeout(300);
    }
    await page.goBack();
    await page.waitForURL(destinationUrl(referrals));
    await page.waitForTimeout(300);
    assert.equal(page.url(),destinationUrl(referrals),'Back must remain on Referrals');
    await page.goForward();
    await page.waitForURL(destinationUrl(ranks));
    await page.waitForTimeout(300);
    assert.equal(page.url(),destinationUrl(ranks),'Forward must remain on Ranks after all handlers');
    await assertUserShell();
  });
  await check('retired development pages are physically absent, never rendered as substitute screens',async()=>{
    const retired = await context.request.get(base+'dev/neon/',{failOnStatusCode:false});
    assert.equal(retired.status(),404,'removed path must be absent from exported Pages');
    assert.equal(staticRoutes.some(route=>route==='dev'||route.startsWith('dev/')),false,
      'No development page may exist in the exported route inventory');
    const html=await retired.text();
    assert.ok(!html.includes('DEMO backend / Neon TEST'));
    assert.ok(!html.includes('Тестовое пополнение через банк'));
    assert.ok(!html.includes('Временный ключ просмотра Admin'));
  });
  await check('offline Admin remains private before server-attested key login',async()=>{
    await visit('admin/');
    // Owner policy: neither a public Pages flag nor offline cache is proof
    // of Admin authorization. Fail closed while the real API is unavailable.
    await page.locator('[data-admin-access="denied"]').waitFor({state:'visible'});
    const pathname=new URL(page.url()).pathname;
    assert.ok(pathname.endsWith('/admin/')||pathname.endsWith('/admin'),
      'Admin deep link should remain addressable without exposing the page');
    assert.equal(await page.locator('[data-admin-primitive="page"]').count(),0,
      'Anonymous/offline user must never receive Admin UI');
    assert.equal(await page.locator('[data-app-navigation="exit-admin"]').count(),0,
      'Anonymous/offline user must never see Admin navigation');
    assert.ok((await page.locator('body').innerText()).includes('Доступ'));
  });
  await check('Browser Shop remains a full local page without external requests',async()=>{
    await visit('shop/');
    await page.locator('[data-public-surface="browser-shop"]').waitFor({state:'visible'});
    assert.ok((await page.locator('body').innerText()).trim().length>25);
  });
  await check('one-pixel visible frames on real React Pages in USER Admin and Shop',async()=>{
    const cases=await verifyFrameThickness(page,{base});
    assert.ok(cases.length>=14,'expected frame matrix across ten color themes');
  });
  await check('all mounted Hero contours stay visibly colored and one pixel across ten CT',async()=>{
    const rows=await verifyVisibleHeroFrames(page,{base});
    assert.equal(rows.length,40,'4 live route heroes x 10 color themes');
  });
  await check('all USER routes keep Theme03 material roles and geometry across ten CT and two widths',async()=>{
    const rows=await verifyColorThemePages(page,{base,artifacts:dir});
    assert.equal(rows.length,26,'13 OWNER-retained USER routes at mobile and desktop');
    assert.ok(rows.every(row=>row.themes===10),'ten themes required for each route');
  });
  await check('design token button pilot preserves computed paint and geometry in USER ADMIN SHOP',async()=>{
    const rows=await verifyDesignTokenPilot(page,{base,artifacts:dir});
    assert.equal(rows.length,42);
  });
  await check('direct deposit and USER notice materials use delivered CSS in all ten CT',async()=>{
    await visit('panels/');
    const rows=await verifyUserNoticeDialogs(page,{artifacts:dir});
    assert.equal(rows.deposit.length,30);
    assert.equal(rows.notices.length,540);
  });
  await check('confirmation dialog computed layout in delivered Pages CSS',async()=>{
    await visit('panels/');
    const shell=page.locator('.efhc-independent-shell[data-interface-app-mode="user"]').first();
    await shell.waitFor({state:'attached'});
    for(const [width,height] of [[320,640],[390,844],[1440,900]]) {
      await page.setViewportSize({width,height});
      const rows=await page.evaluate(()=>{
        const root=document.createElement('div');
        root.className='fixed inset-0 efhc-modal-overlay efhc-user-direct-deposit-portal';
        root.dataset.interfaceAppMode='user';
        root.dataset.modalPortal='body';
        root.dataset.modalSurface='confirmation';
        root.innerHTML='<div class="efhc-modal efhc-modal-sheet w-full"><div class="efhc-modal-header"><div class="efhc-modal-title">Активация панели</div><button type="button" class="efhc-modal-close">×</button></div><div class="efhc-modal-body"><p>Активация панели: 100 EFHC</p><div class="efhc-confirmation-actions"><button type="button">Отмена</button><button type="button">Активировать</button></div></div></div>';
        document.body.appendChild(root);
        const sheet=root.querySelector('.efhc-modal-sheet'),actions=root.querySelector('.efhc-confirmation-actions'),buttons=[...actions.children];
        const close=root.querySelector('.efhc-modal-close');
        for(const el of [sheet,close,...buttons]) el.style.transition='none';
        const probe=document.createElement('span');probe.style.borderTopColor='rgba(var(--efhc-ct-accent-rgb), .30)';root.appendChild(probe);
        const output=[];
        try{
          for(let i=1;i<=10;i++){
            root.dataset.colorThemeId='CT-'+String(i).padStart(2,'0');
            root.dataset.confirmationStyle='user';
            const expected=getComputedStyle(probe).borderTopColor;
            const sheetStyle=()=>{const s=getComputedStyle(sheet);return [s.borderTopColor,s.borderTopWidth,s.borderTopStyle,s.boxShadow]};
            const userFrame=sheetStyle(),otherButtonBackground=getComputedStyle(buttons[0]).backgroundColor;
            root.dataset.confirmationStyle='user-exchange';
            const exchangeFrame=sheetStyle();
            const shell=document.querySelector('.efhc-independent-shell[data-interface-app-mode="user"]');
            const toast=document.createElement('div');toast.className='efhc-user-toast';shell.appendChild(toast);
            const toastStyle=getComputedStyle(toast),toastPaint=[toastStyle.borderTopWidth,toastStyle.borderTopStyle,toastStyle.boxShadow];toast.remove();
            const exchangeControls=[...buttons,close].map(el=>{const s=getComputedStyle(el);return [s.borderTopWidth,s.backgroundColor,s.backgroundImage,s.boxShadow]});
            const r=sheet.getBoundingClientRect(),a=buttons[0].getBoundingClientRect(),b=buttons[1].getBoundingClientRect();
            const style=buttons.map(el=>{const s=getComputedStyle(el);return [s.borderTopWidth,s.borderTopStyle,s.borderTopColor,s.backgroundColor,s.color,s.borderRadius]});
            output.push({theme:root.dataset.colorThemeId,align:getComputedStyle(root).alignItems,display:getComputedStyle(actions).display,centerX:Math.abs(r.x+r.width/2-innerWidth/2),centerY:Math.abs(r.y+r.height/2-innerHeight/2),inside:r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight,gap:b.left-a.right,widthDiff:Math.abs(a.width-b.width),heightDiff:Math.abs(a.height-b.height),minHeight:Math.min(a.height,b.height),style,expected,userFrame,exchangeFrame,otherButtonBackground,exchangeControls,toastPaint});
          }
        }finally{root.remove();}
        return output;
      });
      assert.equal(rows.length,10);
      for(const row of rows){
        assert.equal(row.align,'center',row.theme);
        assert.equal(row.display,'grid',row.theme);
        assert.ok(row.inside&&row.centerX<=2&&row.centerY<=2,JSON.stringify(row));
        assert.ok(row.gap>=8&&row.widthDiff<=1&&row.heightDiff<=1&&row.minHeight>=44,JSON.stringify(row));
        assert.deepEqual(row.style[0],row.style[1],row.theme);
        assert.equal(row.style[0][0],'1px',row.theme);
        assert.equal(row.style[0][1],'solid',row.theme);
        assert.deepEqual(row.userFrame,[row.expected,'1px','solid','none'],row.theme+' standard USER confirmation');
        assert.deepEqual(row.exchangeFrame,row.userFrame,row.theme+' Exchange confirmation');
        assert.deepEqual(row.toastPaint,['1px','solid','none'],row.theme+' USER floating notice');
        assert.notEqual(row.otherButtonBackground,'rgba(0, 0, 0, 0)',row.theme+' non-Exchange button material remains');
        for(const paint of row.exchangeControls) assert.deepEqual(paint,['1px','rgba(0, 0, 0, 0)','none','none'],row.theme+' Exchange actions and close use transparent material');
      }
    }
    await page.setViewportSize({width:390,height:844});
  });
  await check('Portfolio tiles share their list backing and tabs keep the USER page material in ten CT',async()=>{
    await visit('panels/portfolio/');
    const portfolio=page.locator('#panelsPortfolioPage');
    await portfolio.waitFor({state:'visible'});
    const matrix=[],mismatches=[],countdownChecks=[],tabGeometry=[];
    for(const width of [320,390,1440]){
      await page.setViewportSize({width,height:844});
      for(const tab of ['active','archive']){
        await portfolio.locator(`[data-panels-tab-button="${tab}"]`).click();
        await portfolio.locator(`[data-panels-tab-button="${tab}"][data-active="true"]`).waitFor({state:'visible'});
        const {rows,dotRows,tabRows}=await page.evaluate(()=>{
          const html=document.documentElement;
          const shell=document.querySelector('.efhc-independent-shell[data-interface-app-mode="user"]');
          const main=document.querySelector('#efhc-main-content');
          const host=document.querySelector('#panelsPortfolioPage');
          const surface=host.querySelector('.efhc-panels-card-surface');
          const tabs=host.querySelector('.efhc-panels-tabs');
          const active=tabs.querySelector('[data-panels-tab-button][data-active="true"]');
          const inactive=tabs.querySelector('[data-panels-tab-button][data-active="false"]');
          if(!shell||!main||!surface||!active||!inactive)throw Error('Missing live Portfolio elements');
          const original=[html,shell].map(node=>[node,node.getAttribute('data-color-theme-id'),node.getAttribute('data-global-theme-id')]);
          const pc=surface.getAttribute('data-pc');
          const pt=tabs.getAttribute('data-pt');
          const listCard=tabs.closest('.efhc-panels-list-card');
          const cardPt=listCard.getAttribute('data-pt');
          const hint=host.querySelector('.efhc-panels-hint-row > div:first-child');
          const probe=document.createElement('div');
          probe.className='efhc-panel-tile';
          probe.dataset.panelCard=surface.dataset.panelsList;
          probe.setAttribute('aria-hidden','true');
          surface.appendChild(probe);
          const countdown=document.createElement('span');
          countdown.className='efhc-panel-countdown-live';
          probe.appendChild(countdown);
          const canvasBase=document.createElement('span');
          canvasBase.setAttribute('aria-hidden','true');
          canvasBase.style.cssText='position:absolute;visibility:hidden;background-color:var(--tg-bg)';
          main.appendChild(canvasBase);
          const listBacking=canvasBase.cloneNode();
          listBacking.style.setProperty('background-color','color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)','important');
          surface.appendChild(listBacking);
          const motion=document.createElement('style');
          motion.textContent='#panelsPortfolioPage .efhc-panels-tabs > *,#panelsPortfolioPage .efhc-panel-tile{transition:none!important}';
          document.head.appendChild(motion);
          const restore=(node,key,value)=>value===null?node.removeAttribute(key):node.setAttribute(key,value);
          // Chromium may serialize a transparent base as an extra trailing "none"
          // layer. This paints nothing; do not hide any real color/image mismatch.
          const material=node=>{const s=getComputedStyle(node);return [s.backgroundColor,s.backgroundImage.replace(/(?:,\s*none)+$/,'')]};
          const rows=[],dotRows=[],tabRows=[];
          try{
            for(let i=1;i<=10;i++){
              const ct='CT-'+String(i).padStart(2,'0');
              const legacy=String(i).padStart(2,'0'); // Current CT runtime IDs 01–10; legacy input 13 is migration-only.
              for(const node of [html,shell]){
                node.dataset.colorThemeId=ct;
                node.dataset.globalThemeId=legacy;
              }
              const expected=material(listBacking);
              for(const physical of ['PT-01','PT-02','PT-03','PT-10','PT-11']){
                tabs.dataset.pt=physical;
                listCard.dataset.pt=physical;
                const [left,right]=Array.from(tabs.querySelectorAll('[data-panels-tab-button]'),node=>{
                  const {x,y,width,height,right}=node.getBoundingClientRect();
                  return {x,y,width,height,right,scroll:node.scrollWidth,client:node.clientWidth};
                });
                tabRows.push({ct,physical,left,right,align:getComputedStyle(hint).textAlign});
              }
              restore(tabs,'data-pt',pt);
              restore(listCard,'data-pt',cardPt);
              const inactiveMaterial=material(inactive),activeMaterial=material(active);
              const stateInk=node=>{const c=getComputedStyle(node);return [c.color,c.borderTopColor]};
              const activeInk=stateInk(active),inactiveInk=stateInk(inactive);
              if(window.innerWidth===390){
                // OWNER removed only the decorative countdown dot, including archive.
                for(const physical of ['PC-01','PC-02','PC-03','PC-04','PC-05','PC-06','PC-08','PC-09','PC-10']){
                  surface.dataset.pc=physical;
                  const dot=getComputedStyle(countdown,'::before');
                  dotRows.push({ct,physical,content:dot.content});
                }
              }
              for(const physical of ['PC-01','PC-02','PC-03','PC-04','PC-05','PC-06','PC-08','PC-09','PC-10']){
                surface.dataset.pc=physical;
                rows.push({ct,physical,expected,inactive:inactiveMaterial,active:activeMaterial,card:material(probe),list:material(listCard),inner:material(surface),expectedList:material(listBacking),activeInk,inactiveInk});
              }
            }
          }finally{
            for(const [node,color,legacy] of original){
              restore(node,'data-color-theme-id',color);restore(node,'data-global-theme-id',legacy);
            }
            restore(tabs,'data-pt',pt);restore(listCard,'data-pt',cardPt);
            restore(surface,'data-pc',pc);probe.remove();canvasBase.remove();listBacking.remove();motion.remove();
          }
          return {rows,dotRows,tabRows};
        });
        assert.equal(tabRows.length,50);
        for(const row of tabRows){
          const {left,right}=row;
          const label=JSON.stringify({width,tab,...row});
          assert.ok(right.x>=left.right-.5 && Math.abs(left.y-right.y)<=.5,label);
          assert.ok(Math.abs(left.width-right.width)<=.5 && Math.abs(left.height-right.height)<=.5,label);
          assert.ok(left.width>=44 && left.height>=44 && right.width>=44 && right.height>=44,label);
          assert.ok(left.scroll<=left.client+1 && right.scroll<=right.client+1,label);
          if(tab==='active')assert.equal(row.align,'left',label);
          tabGeometry.push({width,tab,...row});
        }
        if(width===390)assert.equal(dotRows.length,90);
        for(const row of dotRows){
          const label=`${row.ct}/${row.physical}/${tab}`;
          assert.equal(row.content,'none',label+' decorative indicator is absent');
          countdownChecks.push({tab,...row});
        }
        assert.equal(rows.length,90);
        for(const row of rows){
          const label=`${width}/${tab}/${row.ct}/${row.physical}`;
          matrix.push({width,tab,...row});
          for(const [target,actual,expected] of [
            ['card has no independent fill',row.card,['rgba(0, 0, 0, 0)','none']],
            ['list owns the rendered backing',row.list,row.expectedList],
            ['inner list has no independent fill',row.inner,['rgba(0, 0, 0, 0)','none']],
            ['unselected tab keeps page material',row.inactive,row.expected],
            ['selected tab keeps page material',row.active,row.expected],
          ]){
            if(JSON.stringify(actual)!==JSON.stringify(expected))mismatches.push({label,target,actual,expected});
          }
          if(row.expectedList[0]==='rgba(0, 0, 0, 0)')mismatches.push({label,target:'list backing token missing'});
          if(JSON.stringify(row.activeInk)===JSON.stringify(row.inactiveInk))mismatches.push({label,target:'selected tab lost state ink/edge',actual:row.activeInk});
        }
      }
    }
    await fs.writeFile(dir+'/portfolio-page-material.json',JSON.stringify({matrix,mismatches,countdownChecks,tabGeometry},null,2));
    assert.equal(countdownChecks.length,180,'absence of countdown dots in archive and active across nine physical PC templates and ten themes');
    assert.equal(matrix.length,540,'complete Portfolio material matrix');
    assert.equal(tabGeometry.length,300,'five tab layouts, ten themes, three widths, both selections');
    assert.equal(mismatches.length,0,JSON.stringify(mismatches.slice(0,12)));
    await page.setViewportSize({width:390,height:844});
  });
  await check('Portfolio PT selector dots sit directly above the two tabs only while editing',async()=>{
    await visit('panels/portfolio/');
    const portfolio=page.locator('#panelsPortfolioPage');
    const tabs=portfolio.locator('[data-interface-variant-group="PT"]');
    const dots=portfolio.locator('[data-indicator-group="PT"]');
    const edit=page.locator('.efhc-interface-customization-button');
    for(const width of [320,390]){
      await page.setViewportSize({width,height:844});
      await dots.waitFor({state:'hidden'});
      await edit.click();
      await dots.waitFor({state:'visible'});
      assert.equal(await page.locator('[data-indicator-group="PT"]').count(),1);
      assert.equal(await dots.locator('[data-slot-state="available"]').count(),5);
      const before=await dots.locator('[data-active="true"]').evaluate(node=>[...node.parentElement.children].indexOf(node));
      const aligned=await tabs.evaluate(node=>{
        const buttons=node.querySelectorAll('[data-panels-tab-button]');
        const left=buttons[0].getBoundingClientRect(),right=buttons[1].getBoundingClientRect();
        const rail=node.previousElementSibling.getBoundingClientRect();
        return Math.abs((left.left+right.right)/2-(rail.left+rail.right)/2)<1 &&
          rail.bottom<=Math.min(left.top,right.top) && Math.min(left.top,right.top)-rail.bottom<16;
      });
      assert.equal(aligned,true,width+'px dots centered above the tabs');
      await tabs.press('ArrowRight');
      await page.waitForFunction(previous=>{
        const rail=document.querySelector('#panelsPortfolioPage [data-indicator-group="PT"]');
        return [...rail.children].indexOf(rail.querySelector('[data-active="true"]'))===(previous+1)%5;
      },before);
      await tabs.press('ArrowLeft');
      await edit.click();
      await dots.waitFor({state:'hidden'});
    }
  });
  await check('official TonConnect viewport without host stylesheet interference',async()=>{
    await visit();
    await page.locator('link[data-efhc-visual-authority]').first().waitFor({state:'attached'});
    const cases=await verifyOfficialWalletViewport(browser,page,{base,artifacts:dir});
    assert.equal(cases.length,5);
  });
  await check('removed browser finance store does not reappear',async()=>{
    await visit();
    assert.equal(await page.evaluate(()=>localStorage.getItem('efhc:react:unified-demo:v893')),null);
  });
  await check('Portfolio values fit on one line and only descriptions justify',()=>verifyPortfolioOneLine(page,base));
  if(process.env.EFHC_PERSISTENCE_FULL==='1'){
    await check('protected Portfolio CT04 geometry in all ten themes',async()=>{
      await verifyPortfolioThemeHeights(page,{base,artifacts:dir});
    });
    await check('protected Header materials in six designs across themes',async()=>{
      const cases=await verifyHeaderMaterials(page,{base,artifacts:dir});
      assert.equal(cases.length,124);
    });
  }
  await check('OWNER manual ranking refresh and preference retention',()=>{
    const test=fileURLToPath(new URL('../regression/current-ranks-manual-refresh.test.mjs',import.meta.url));
    const dependencies=process.env.EFHC_SERWIST_PACKAGE_JSON || process.env.EFHC_FRONTEND_DEPENDENCIES || process.env.RUNNER_TEMP + '/efhc-parity-build/package.json';
    execFileSync(process.execPath,['--test',test],{
      env:{...process.env,EFHC_FRONTEND_DEPENDENCIES:dependencies},stdio:'inherit',timeout:30000,
    });
  });
  await check('OWNER ranking profile name display',()=>{
    const test=fileURLToPath(new URL('../regression/current-ranks-profile-name.test.mjs',import.meta.url));
    execFileSync(process.execPath,['--test',test],{stdio:'inherit',timeout:30000});
  });
  await check('OWNER compact mixed tariff panel layouts',()=>verifyAdaptivePanelContents({browser,base,settingsKey:settingsStorageKey}));
  await check('no unhandled React or hydration exceptions',async()=>{
    assert.deepEqual(errors,[]);
  });
}finally{
  await fs.writeFile(dir+'/persistent-pages.json',JSON.stringify({base,results,errors,full:process.env.EFHC_PERSISTENCE_FULL==='1'},null,2));
  await context.unrouteAll({behavior:'ignoreErrors'});
  await browser.close();
}
if(results.some(item=>item.status==='FAIL'))process.exitCode=1;
