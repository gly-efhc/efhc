/** Read-only rendered comparison: real installed official SDK, same browser,
 * same viewport, with and without the actual exported EFHC styles and real Modal. No wallet
 * selected for a real wallet, no transaction or external traffic. One local
 * SDK probe reproduces the browser-only oversized binding proof failure.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';

export async function verifyOfficialWalletViewport(browser, page, {base,artifacts}) {
  const packageFile=process.env.EFHC_SERWIST_PACKAGE_JSON || fileURLToPath(new URL('../../../frontend/package.json',import.meta.url));
  const {build}=createRequire(packageFile)('esbuild');
  const modalSource=path.join(path.dirname(packageFile),'src/components/ui/Modal.tsx');
  const {outputFiles}=await build({stdin:{contents:`
    import {TonConnectUI} from '@tonconnect/ui';
    import {TonConnect, CHAIN} from '@tonconnect/sdk';
    import React from 'react';
    import {createRoot} from 'react-dom/client';
    import {Modal} from ${JSON.stringify(modalSource)};
    function Probe(){
      const [open,setOpen]=React.useState(false);
      return React.createElement(React.Fragment,null,
        React.createElement('button',{id:'probe-open-efhc',onClick:()=>setOpen(true)},'Open EFHC'),
        React.createElement(Modal,{open,onClose:()=>setOpen(false),title:'EFHC probe',portalColorThemeId:'CT-01',referenceLayout:'deposit'},
          React.createElement('button',{id:'probe-efhc-action',type:'button'},'EFHC')));
    }
    if(new URL(location.href).searchParams.get('host')==='efhc')createRoot(document.getElementById('__next')).render(React.createElement(Probe));
    const ui=new TonConnectUI({manifestUrl:new URL('tonconnect-manifest.json',location.href).href,widgetRootId:'efhc-wallet-overlay-root',restoreConnection:false,enableAndroidBackHandler:false,uiPreferences:{theme:'DARK'}});
    window.openOfficialWallet=()=>ui.openModal();
    window.closeOfficialWallet=()=>ui.closeModal();
    window.probeOfficialBindingLink=(payload)=>{
      const storage=new Map();
      const connector=new TonConnect({manifestUrl:new URL("tonconnect-manifest.json",location.href).href,
        storage:{getItem:async k=>storage.get(k)??null,setItem:async(k,v)=>{storage.set(k,v);},removeItem:async k=>{storage.delete(k);}},
        analytics:{mode:"off"},disableAutoPauseConnection:true});
      const stop=new AbortController();
      try{
        connector.setConnectionNetwork(CHAIN.MAINNET);
        const link=connector.connect({universalLink:"https://fixture.invalid/connect",bridgeUrl:new URL("probe-bridge",location.href).href},
          {request:{tonProof:payload},signal:stop.signal});
        return {link,request:JSON.parse(new URL(link).searchParams.get("r"))};
      }catch(error){return {error:String(error)};}
      finally{stop.abort();}
    };
  `,resolveDir:path.dirname(packageFile)},bundle:true,platform:'browser',format:'iife',write:false,define:{'process.env.NODE_ENV':'"production"'},plugins:[{name:'probe-labels-only',setup(plugin){
    // The isolated real EFHC Modal needs only the translation hook, not the full Layout or live USER context.
    plugin.onResolve({filter:/^\.\.\/\.\.\/hooks\/useT$/},args=>args.importer===modalSource?{path:'probe-labels',namespace:'probe-labels'}:undefined);
    plugin.onLoad({filter:/.*/,namespace:'probe-labels'},()=>({contents:'export function useT(){return key=>key;}',loader:'js'}));
  }}]});
  const script=outputFiles[0].text;
  const styles=await page.locator('link[rel="stylesheet"]').evaluateAll(nodes=>nodes.map(node=>node.href));
  assert.ok(styles.some(href=>href.includes('/_next/')),'compiled EFHC stylesheet missing');
  const origin=new URL(base).origin;
  const cases=[];
  for(const [width,height,mobile] of [[320,640,true],[390,844,true],[430,932,true],[768,1024,false],[1440,900,false]]) {
    const context=await browser.newContext({viewport:{width,height},isMobile:mobile,hasTouch:mobile,reducedMotion:'reduce',serviceWorkers:'block',...(mobile?{userAgent:'Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Mobile Safari/537.36'}:{})});
    try {
      await context.route('**/*',route=>{
        const url=new URL(route.request().url());
        if(url.origin!==origin)return route.abort();
        if(url.pathname.endsWith('/wallet-viewport-probe.js'))return route.fulfill({contentType:'application/javascript',body:script});
        if(url.pathname.endsWith('/wallet-viewport-probe.html')){
          const integrated=url.searchParams.get('host')==='efhc';
          const links=integrated?styles.map(href=>'<link rel="stylesheet" href="'+href.replaceAll('&','&amp;').replaceAll('"','&quot;')+'">').join(''):'';
          return route.fulfill({contentType:'text/html',body:'<!doctype html><html data-reduce-motion="1" data-theme="dark" data-interface-app-mode="user" data-color-theme-id="CT-01"><head><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><style>html,body{margin:0}</style>'+links+'</head><body'+(integrated?' class="efhc-first-paint-body"':'')+'><div id="__next"></div><div id="efhc-wallet-overlay-root"></div>'+'<script src="wallet-viewport-probe.js"></script></body></html>'});
        }
        return route.continue();
      });
      const read=async(host)=>{
        const probe=await context.newPage();
        try{
          await probe.goto(new URL('wallet-viewport-probe.html?host='+host,base).href,{waitUntil:'load'});
          await probe.waitForFunction(()=>typeof window.openOfficialWallet==='function');
          const efhc=probe.locator('[data-modal-portal="body"][role="dialog"]');
          if(host==='efhc'){
            await probe.locator('#probe-open-efhc').click();
            await efhc.waitFor({state:'visible'});
            await probe.waitForFunction(()=>document.getElementById('__next').inert&&document.body.style.overflow==='hidden');
            assert.equal(await probe.locator('#efhc-wallet-overlay-root').evaluate(el=>el.inert),false);
          }
          await probe.evaluate(()=>window.openOfficialWallet());
          const dialog=probe.locator('#efhc-wallet-overlay-root').getByRole('dialog');
          await dialog.waitFor({state:'visible',timeout:15000});
          await probe.waitForTimeout(700);
          const rect=await dialog.boundingBox();
          assert.ok(rect,'official dialog has a rendered box');
          assert.ok(rect.x>=-2&&rect.x+rect.width<=width+2&&rect.y>=-2&&rect.y+rect.height<=height+2,JSON.stringify({host,width,height,rect}));
          assert.ok(Math.abs(rect.x+rect.width/2-width/2)<=3,JSON.stringify({host,width,rect}));
          assert.equal(await dialog.evaluate(el=>!!el.closest('[inert]')),false);
          assert.equal(await dialog.evaluate(el=>{const r=el.getBoundingClientRect();return !!el.closest('#efhc-wallet-overlay-root')?.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));}),true,'official wallet surface must be above the EFHC dialog');
          // Reproduce in a real mobile Chromium document with the official
          // SDK (not the Node branch that skips domain/payload validation).
          if(host==='efhc' && width===390){
            const nonce='aBcD1234_567890-12345678',expiry=Math.floor(Date.now()/1000)+540;
            const oldClaims={v:2,d:'efhc.link',n:nonce,e:expiry,o:'a'.repeat(64),c:'-239'};
            const oversized='efhc_bind_recover.'+Buffer.from(JSON.stringify(oldClaims)).toString('base64url')+'.'+'a'.repeat(64);
            const compact='efhc_bind_compact.'+nonce+'.'+expiry+'.'+'a'.repeat(64);
            const results=await probe.evaluate(({oversized,compact})=>({old:window.probeOfficialBindingLink(oversized),next:window.probeOfficialBindingLink(compact)}),{oversized,compact});
            assert.match(results.old.error,/tonProof.*exceeds 128 bytes limit/);
            assert.equal(results.next.error,undefined);
            assert.equal(new URL(results.next.link).origin,'https://fixture.invalid');
            assert.deepEqual(results.next.request.items.find(item=>item.name==='ton_proof'),{name:'ton_proof',payload:compact});
            console.log('TONCONNECT_BROWSER_BINDING_LINK_PASS old_bytes=285 new_bytes=118 no_wallet=true');
          }
          let interaction=null;
          if(host==='efhc'){
            assert.equal(await probe.locator('#__next').evaluate(el=>el.inert),true);
            const safeButton=dialog.locator('button:not([disabled]):visible').first();
            await safeButton.focus();
            assert.equal(await dialog.evaluate(el=>el.contains(document.activeElement)),true,'official dialog must accept focus');
            await probe.keyboard.press('Tab');
            assert.equal(await efhc.evaluate(el=>el.contains(document.activeElement)),false,'EFHC must not trap wallet Tab');
            await probe.keyboard.press('Escape');
            assert.equal(await efhc.isVisible(),true,'wallet Escape must not dismiss EFHC deposit');
            interaction={backgroundInert:true,officialFocus:true,efhcTabNotIntercepted:true,efhcEscapeNotIntercepted:true};
          }
          await probe.evaluate(()=>window.closeOfficialWallet());
          await dialog.waitFor({state:'hidden'});
          if(host==='efhc'){
            assert.equal(await efhc.isVisible(),true);
            assert.equal(await probe.locator('#__next').evaluate(el=>el.inert),true);
            await efhc.getByRole('button',{name:'common.close'}).click();
            await efhc.waitFor({state:'hidden'});
            await probe.waitForFunction(()=>!document.getElementById('__next').inert&&document.body.style.overflow!=='hidden');
            interaction.backgroundRestored=true;
          }
          return {rect,interaction};
        }finally{await probe.close()}
      };
      const {rect:clean}=await read('clean');
      const {rect:integrated,interaction}=await read('efhc');
      cases.push({width,height,clean,integrated,interaction});
      for(const key of ['x','y','width','height'])assert.ok(Math.abs(clean[key]-integrated[key])<=4,JSON.stringify({width,height,key,clean,integrated}));
    }finally{await context.close()}
  }
  await fs.mkdir(artifacts,{recursive:true});
  await fs.writeFile(path.join(artifacts,'official-wallet-viewport.json'),JSON.stringify(cases,null,2));
  return cases;
}
