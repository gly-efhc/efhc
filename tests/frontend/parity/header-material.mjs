import assert from 'node:assert/strict';
import fs from 'node:fs/promises';

const reference=JSON.parse(await fs.readFile(new URL('./header-material-reference.json',import.meta.url)));
const physical=['HS-03','HS-06','HS-07','HS-10','HS-11','HS-13'];
const accents=[[110,168,255],[115,174,252],[167,139,250],[34,158,217],[229,191,88],[217,70,239],[127,180,255],[143,134,255],[88,199,180],[197,161,90]];
// Chromium may serialize equivalent colors as rgba() or color(srgb ...).
const normalize=value=>value.replace(/color\(srgb ([\d.]+) ([\d.]+) ([\d.]+)(?: \/ ([\d.]+))?\)/g,(_,r,g,b,a='1')=>`rgba(${[r,g,b].map(n=>Math.round(Number(n)*255)).join(', ')}, ${a})`)
 .replace(/rgba?\((\d+), (\d+), (\d+)(?:, ([\d.]+))?\)/g,(_,r,g,b,a='1')=>`color(${r},${g},${b},${Math.round(Number(a)*255)})`);
const recolor=(value,rgb)=>value.replace(/rgba\(167, 139, 250, ([\d.]+)\)/g,(_,a)=>`rgba(${rgb.join(', ')}, ${a})`)
 .replaceAll('rgb(167, 139, 250)',`rgb(${rgb.join(', ')})`)
 .replace(/color\(srgb 0\.654902 0\.545098 0\.980392 \/ ([\d.]+)\)/g,(_,a)=>`rgba(${rgb.join(', ')}, ${a})`);
function readMaterials(selectors){
 return Object.fromEntries(selectors.map(selector=>{const s=getComputedStyle(document.querySelector(selector));return [selector,{background:s.background,borderColor:s.borderColor,color:s.color,boxShadow:s.boxShadow}];}));
}
function compareMaterials(actual,hs,rgb,label,{user=false}={}){
 const source=reference.cases.find(x=>x.hs===hs);assert.ok(source,hs);
 for(const [selector,properties] of Object.entries(source.parts))for(const [property,value] of Object.entries(properties)){
  if(user && selector.includes("HUB"))continue; // USER HUB has a newer, separate OWNER canon below.
  let expected=recolor(value,rgb);
  if(property==="background"&&user){
   if(selector===".efhc-game-header"){
    expected="rgba(0, 0, 0, 0) none repeat scroll 0% 0% / auto padding-box border-box";
   }else if(selector===".efhc-header-divider"||selector.includes(".efhc-header-action")){
    const alpha=selector === ".efhc-header-divider" ? .98 : hs === "HS-06" ? .48 : hs === "HS-07" ? .72 : .86;
    expected="rgba("+rgb.map(value=>Math.round(value*.05)).join(", ")+", "+alpha+")"+ " none repeat scroll 0% 0% / auto padding-box border-box";
   }
  }
  assert.equal(normalize(actual[selector][property]),normalize(expected),`${label}: ${selector} ${property}`);
 }
}

function readProtectedContent(){
 const properties=['background','color','boxShadow','borderWidth','borderColor','borderRadius','fontFamily','fontSize','fontWeight','lineHeight','padding','margin','gap','display','gridTemplateColumns'];
 const main=document.querySelector('#efhc-main-content');assertMain(main);
 function assertMain(value){if(!value)throw Error('protected main content missing');}
 return [main,...main.querySelectorAll('*')].map(element=>{
  const style=getComputedStyle(element),rect=element.getBoundingClientRect();
  return {tag:element.tagName,text:element.children.length?null:element.textContent,
   rect:[rect.x,rect.y,rect.width,rect.height],style:Object.fromEntries(properties.map(p=>[p,style[p]]))};
 });
}

async function verifyProtectedContent(page,route){
 await page.clock.pauseAt(new Date(await page.evaluate(()=>Date.now()+250)));
 // JS clock control does not pause compositor width transitions. Settle only
 // visual motion during this two-state measurement; runtime CSS is untouched.
 const motion=await page.addStyleTag({content:'#efhc-main-content,#efhc-main-content *{transition:none!important;animation:none!important}'});
 const before=await page.evaluate(readProtectedContent);
 await page.evaluate(()=>{const link=document.querySelector('link[data-efhc-visual-adapter="header-material"]');if(!link?.sheet)throw Error('Header material delivery missing');link.sheet.disabled=true;});
 const original=await page.evaluate(readProtectedContent);
 assert.deepEqual(before,original,`${route}: enabling the Header contract must not alter protected main content, styles or geometry`);
 await page.evaluate(()=>{document.querySelector('link[data-efhc-visual-adapter="header-material"]').sheet.disabled=false;});
 await motion.evaluate(element=>element.remove());
 await page.clock.resume();return {route,elements:before.length};
}

export async function verifyHeaderMaterials(parentPage,{base,artifacts,widths=[320,1440]}={}){
 const context=await parentPage.context().browser().newContext(),page=await context.newPage(),results=[],protectedResults=[],errors=[];
 page.setDefaultTimeout(15000);page.on('pageerror',e=>errors.push(e.message));
 await context.route('**/*',async route=>{
  if(new URL(route.request().url()).origin!==new URL(base).origin)return route.abort();
  return new URL(base).protocol==='https:'?route.fulfill({response:await route.fetch({maxRedirects:0})}):route.continue();
 });
 await context.addInitScript(()=>{
  if(!localStorage.getItem('EFHC_USER_SETTINGS_V1'))localStorage.setItem('EFHC_USER_SETTINGS_V1',JSON.stringify({interface_settings_version:4,lang:'ru',color_theme_id:'CT-01',interface_variants:{HS:'HS-01',PH:'PH-01'},music_enabled:false}));
 });
 await page.clock.install({time:new Date()});
 try{
  for(const width of widths){
   await page.setViewportSize({width,height:844});await page.goto(base+'panels/',{waitUntil:'domcontentloaded'});
   await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:30000});
   await page.mouse.move(12,12);await page.locator('.efhc-interface-customization-button').click();
   for(const hs of physical){
    assert.equal(await page.locator('.efhc-game-header').getAttribute('data-hs'),hs,'independent Header designs retain their identities/order');
    for(let color=1;color<=10;color++){
     const ct='CT-'+String(color).padStart(2,'0');await page.waitForFunction(ct=>document.documentElement.dataset.colorThemeId===ct,ct);
     const materials=await page.evaluate(readMaterials,Object.keys(reference.cases[0].parts));
     compareMaterials(materials,hs,accents[color-1],`${width}/${hs}/${ct}`,{user:true});
     await assertOrdinaryHub(page,`${width}/${hs}/${ct}`);
     results.push({width,hs,ct,materials});
     await page.locator('[data-color-theme-control="true"]').click();
    }
    await page.locator('[data-interface-variant-group="HS"]').press('ArrowRight');
   }
   // The separate shared-header check compares real saved USER settings across routes.
   await page.locator('.efhc-interface-customization-button').click();
   for(const route of ['admin/','admin/bank/']){
    await page.goto(base+route,{waitUntil:'domcontentloaded'});await page.locator('.efhc-game-header').waitFor();
    const hs=await page.locator('.efhc-game-header').getAttribute('data-hs');
    const materials=await page.evaluate(readMaterials,Object.keys(reference.cases[0].parts));
    assert.equal((await page.locator('.efhc-header-divider').evaluate(node=>getComputedStyle(node).getPropertyValue('--efhc-header-material-accent').trim())).toLowerCase(), '#6ea8ff', 'Admin Header follows saved CT01');
    assert.equal(await page.locator('.efhc-independent-shell').getAttribute('data-color-theme-id'),null,'do not apply USER theme attributes to Admin content');
    results.push({width,route,hs,ct:'CT-01',materials});
   }
   for(const route of ['', 'panels/portfolio/', 'hub/', 'admin/bank/']){
    await page.goto(base+route,{waitUntil:'domcontentloaded'});
    await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:30000});
    await page.locator('#efhc-main-content').waitFor();
    if(route==='panels/portfolio/')await page.locator('.efhc-panel-tile').first().waitFor();
    if(route==='admin/bank/')await page.locator('[data-bank-state="ready"]').waitFor({state:'attached'});
    protectedResults.push({width,...await verifyProtectedContent(page,route||'Energy')});
   }
  }
  assert.deepEqual(errors,[]);return results;
 }finally{
  if(artifacts){await fs.mkdir(artifacts,{recursive:true});await fs.writeFile(artifacts+'/header-material.json',JSON.stringify({reference:reference.source_head,results,protectedResults,errors},null,2));}
  await context.unrouteAll({behavior:'ignoreErrors'});await context.close();
 }
}

async function assertOrdinaryHub(page,label){
 const [current,expected]=await page.locator('[data-action="HUB"][data-ordinary-header-action="true"]').evaluate(node=>{
  const control=node.querySelector('span'),probe=document.createElement('span');
  probe.style.cssText='color:var(--tg-text);border:1px solid rgba(var(--efhc-ct-accent-rgb),.30);position:absolute;pointer-events:none';
  node.parentElement.appendChild(probe);
  try{
   const s=getComputedStyle(node),r=getComputedStyle(probe);
   return [[s.backgroundColor,s.backgroundImage,s.borderTopWidth,s.borderTopColor,s.boxShadow,getComputedStyle(control).color],
    ['rgba(0, 0, 0, 0)','none','1px',r.borderTopColor,'none',r.color]];
  }finally{probe.remove();}
 });
 assert.deepEqual(current,expected,label+" actual HUB paint must follow CT03 material without copying its accent");
}

export async function verifyOrdinaryHubAcrossThemes(browser,base,settingsKey) {
 const context=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
 try {
  const origin=new URL(base).origin;
  await context.route('**/*',route=>new URL(route.request().url()).origin===origin?route.continue():route.abort());
  await context.addInitScript(key=>{
   if(!localStorage.getItem(key))localStorage.setItem(key,JSON.stringify({interface_settings_version:4,lang:'ru',color_theme_id:'CT-01',interface_variants:{HS:'HS-01'},music_enabled:false}));
  },settingsKey);
  const page=await context.newPage();
  await page.goto(base+'panels/',{waitUntil:'domcontentloaded',timeout:30000});
  await page.locator('.efhc-entry-splash[aria-hidden="false"]').waitFor({state:'hidden',timeout:30000});
  await page.addStyleTag({content:'[data-action="HUB"],[data-action="HUB"] > span,.efhc-game-header .efhc-game-header_status{transition:none!important;animation:none!important}'});
  await page.locator('.efhc-interface-customization-button').click();
  for(const hs of physical){
   await page.waitForFunction(value=>document.querySelector('.efhc-game-header').dataset.hs===value,hs);
   for(let i=1;i<=10;i++){
    const ct='CT-'+String(i).padStart(2,'0');
    await page.waitForFunction(value=>document.documentElement.dataset.colorThemeId===value,ct);
    await assertOrdinaryHub(page,hs+'/'+ct);
    const badges=await page.locator('.efhc-game-header .efhc-game-header_status:is([data-status="activ"],[data-status="vip"])').evaluateAll(nodes=>nodes.map(node=>{
      const restore=node.getAttribute("data-active");
      try{
        return {kind:node.dataset.status,states:[true,false].map(on=>{
          node.dataset.active=String(on);
          const s=getComputedStyle(node);
          return {on,color:s.color,textShadow:s.textShadow,boxShadow:s.boxShadow};
        })};
      }finally{
        if(restore===null)node.removeAttribute("data-active");else node.setAttribute("data-active",restore);
      }
    }));
    assert.deepEqual(badges.map(badge=>badge.kind).sort(),["activ","vip"],hs+'/'+ct);
    for(const badge of badges)for(const row of badge.states){
      const label=hs+'/'+ct+'/'+badge.kind+'/'+row.on;
      assert.equal(row.textShadow,"none",label+" no neon text halo");
      assert.equal(row.boxShadow,"none",label+" no neon box halo");
      if(row.on)assert.equal(normalize(row.color),normalize('rgb('+accents[i-1].join(', ')+')'),label+" palette accent remains");
    }
    await page.locator('[data-color-theme-control="true"]').click();
   }
   await page.locator('[data-interface-variant-group="HS"]').press('ArrowRight');
  }
  console.log('USER_HUB_ORDINARY_CANON_PASS themes=10 layouts=6 cases=60');
 } finally { await context.close(); }
}
