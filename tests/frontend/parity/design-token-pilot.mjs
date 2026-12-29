/** One pilot; exact old declarations are restored in the delivered CSSOM for an A/B comparison.
 * Admin remains private: if access is denied, use only an isolated renderer probe.
 * Do not touch the official TonConnect host or trigger financial operations.
 */
import assert from 'node:assert/strict';
import {readFileSync,writeFileSync} from 'node:fs';
const catalog=JSON.parse(readFileSync(new URL('../../../frontend/src/design-system/color-theme-registry.json',import.meta.url),'utf8')).themes;
const baseValues={"bg":"#0a0a0f","surface":"rgba(24, 24, 28, 0.72)","surface-strong":"rgba(18, 18, 22, 0.92)","card":"rgba(22, 22, 28, 0.70)","gold":"#f4d27a","gold-strong":"#e8c15f","energy":"#ff8a1f","dashboard-bg":"#07080d","dashboard-surface":"rgba(15, 18, 28, 0.88)","dashboard-panel":"rgba(22, 26, 39, 0.86)","dashboard-border":"rgba(255, 255, 255, 0.10)","dashboard-success":"#43d17a","dashboard-warning":"#ffbd4a","dashboard-danger":"#ff6370","dashboard-info":"#72a7ff"};
const retiredNames=[...Object.keys(baseValues),"dashboard-accent"];
const baseline={
 primary:{background:'var(--tg-button)',color:'var(--tg-button-text)',border:'1px solid var(--tg-hint)'},
 secondary:{background:'var(--tg-secondary-bg)',color:'var(--tg-text)',border:'1px solid var(--tg-hint)'},
 ghost:{background:'transparent',color:'var(--tg-text)',border:'1px solid transparent'}
};
export async function verifyDesignTokenPilot(page,{base,artifacts}){
 const results=[];
 for(const [route,mode,selector] of [
  ['', 'user','.efhc-independent-shell[data-interface-app-mode="user"]'],
  ['admin/','admin','[data-interface-app-mode="admin"]'],
  ['browser-shop/','shop-landing','.efhc-shop-site[data-interface-app-mode="shop-landing"]']
 ]){
  await page.goto(base+route,{waitUntil:'domcontentloaded',timeout:20000});
  await page.waitForFunction(({selector,mode})=>document.querySelector(selector)||(mode==='admin'&&document.querySelector('[data-admin-access="denied"]')),{selector,mode});
  const rows=await page.evaluate(({selector,mode,catalog,baseline,baseValues,retiredNames})=>{
   const html=document.documentElement;
   let host=document.querySelector(selector);
   const isolated=!host;
   if(isolated){
    if(mode!=='admin'||!document.querySelector('[data-admin-access="denied"]'))throw Error('Missing renderer or access denial');
    host=document.createElement('div');host.dataset.interfaceAppMode='admin';document.body.appendChild(host);
   }
   const ancestors=[...new Set([html,host,host.closest('.efhc-frontend-shell')].filter(Boolean))];
   const keys=['data-theme','data-color-theme-id','data-global-theme-id','data-admin-active-color-theme-id','data-shop-theme'];
   const saved=ancestors.map(el=>({el,attrs:keys.map(key=>[key,el.getAttribute(key)]),style:el.getAttribute('style')}));
   const restore=(el,key,value)=>value===null?el.removeAttribute(key):el.setAttribute(key,value);
   const rules=[];
   const walk=list=>{for(const rule of list){if(rule.selectorText&&rule.style?.getPropertyValue('--_efhc-button-fill'))rules.push(rule);if(rule.cssRules)walk(rule.cssRules);}};
   for(const sheet of document.styleSheets){let list;try{list=sheet.cssRules;}catch{continue;}walk(list);}
   const variants=Object.keys(baseline);
   const targets=Object.fromEntries(variants.map(name=>[name,rules.find(rule=>rule.selectorText.split(',').map(x=>x.trim()).includes('.efhc-btn-'+name))]));
   if(variants.some(name=>!targets[name]))throw Error('Missing compiled pilot declarations: '+variants.filter(n=>!targets[n]).join(','));
   const cssText=Object.fromEntries(variants.map(name=>[name,targets[name].style.cssText]));
   const sample=variants.map(name=>{
    const node=document.createElement('button');
    node.type='button';node.textContent='EFHC';
    node.className='inline-flex items-center justify-center rounded-2xl px-4 py-2 border text-sm font-semibold efhc-btn-'+name;
    node.style.transition='none';host.appendChild(node);return node;
   });
   const properties=['color','backgroundColor','backgroundImage','borderTopColor','borderRightColor','borderBottomColor','borderLeftColor','borderTopWidth','borderTopStyle','borderRadius','boxShadow','fontFamily','fontSize','fontWeight','paddingTop','paddingRight','paddingBottom','paddingLeft','lineHeight','height','width'];
   const styles=()=>sample.map(el=>{const c=getComputedStyle(el);return Object.fromEntries(properties.map(key=>[key,c[key]]));});
   const colorProbe=document.createElement('span');host.appendChild(colorProbe);
   function resolved(value){colorProbe.style.color='';colorProbe.style.color=value;if(!colorProbe.style.color)throw Error('Invalid token color '+value);return getComputedStyle(colorProbe).color;}
   const output=[];
   try{
    const palette=mode==='shop-landing'?[{id:'SHOP',accent:null}]:catalog;
    for(const brightness of ['dark','light'])for(const ct of palette){
     html.dataset.theme=brightness;
     if(mode==='shop-landing'){html.dataset.shopTheme=brightness;host.dataset.shopTheme=brightness;}
     else if(mode==='admin'){html.dataset.adminActiveColorThemeId=ct.id;html.style.setProperty('--efhc-admin-palette-accent',ct.accent);}
     else for(const el of ancestors){el.dataset.colorThemeId=ct.id;el.dataset.globalThemeId=ct.id.slice(3);}
     const actual=styles();
     for(const name of variants)for(const [prop,value] of Object.entries(baseline[name]))targets[name].style.setProperty(prop,value);
     const prior=styles();
     for(const name of variants)targets[name].style.cssText=cssText[name];
     for(const [name,value] of Object.entries(baseValues)){
      const key='--efhc-base-'+name;
      const token=getComputedStyle(html).getPropertyValue(key).trim();
      if(!token||resolved(token)!==resolved(value))throw Error('Consumed base role '+key+' '+token+' expected '+value);
     }
     for(const name of retiredNames){
      const key='--color-efhc-'+name;
      if(getComputedStyle(html).getPropertyValue(key).trim())throw Error('Retired utility still emitted '+key);
     }
     if(getComputedStyle(html).getPropertyValue('--efhc-base-dashboard-accent').trim())throw Error('Retired base accent still emitted');
     output.push({contour:mode,palette:ct.id,brightness,isolated,prior,actual});
    }
   }finally{
    for(const name of variants)targets[name].style.cssText=cssText[name];
    for(const el of sample)el.remove();colorProbe.remove();
    for(const {el,attrs,style} of saved){for(const [k,v] of attrs)restore(el,k,v);restore(el,'style',style);}
    if(isolated)host.remove();
   }
   return output;
  },{selector,mode,catalog,baseline,baseValues,retiredNames});
  for(const row of rows)assert.deepEqual(row.actual,row.prior,`${mode} ${row.palette} ${row.brightness}`);
  results.push(...rows);
  // Visual evidence derived from the measured, browser-computed A/B specimens.
  // A separate blank page prevents the frozen layout from altering the contact sheet.
  const visual=await page.context().newPage();
  try{
   await visual.setViewportSize({width:1100,height:1100});
   await visual.setContent('<!doctype html><html><body style="font:14px Arial;margin:12px"><h1>Computed pilot appearance: baseline / candidate</h1><main></main></body></html>');
   await visual.evaluate(rows=>{
    const main=document.querySelector('main');
    for(const row of rows){
     const line=document.createElement('div');line.style.cssText='display:grid;grid-template-columns:135px 1fr 1fr;gap:10px;align-items:center;padding:5px;background:'+(row.brightness==='dark'?'#0a0a0f;color:#fff':'#f6f7fb;color:#0b0b10');
     const label=document.createElement('span');label.textContent=row.contour+' '+row.palette+' '+row.brightness;line.append(label);
     for(const side of ['prior','actual']){const group=document.createElement('div');group.style.cssText='display:flex;gap:8px';row[side].forEach((style,i)=>{const button=document.createElement('button');button.textContent=['Primary','Secondary','Ghost'][i];Object.assign(button.style,style,{boxSizing:'border-box'});group.append(button);});line.append(group);}
     main.append(line);
    }
   },rows);
   await visual.screenshot({path:artifacts+'/design-token-pilot-'+mode+'.png',fullPage:true,animations:'disabled'});
  }finally{await visual.close();}
 }
 assert.equal(results.length,42,'USER 20, ADMIN 20, Browser Shop 2');
 writeFileSync(artifacts+'/design-token-pilot.json',JSON.stringify({matrix:results,comparison:'same delivered CSSOM, pre-pilot declarations versus private token declarations'},null,2)+'\n');
 return results;
}
