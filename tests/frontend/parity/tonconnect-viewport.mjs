/** Read-only rendered comparison: real installed official SDK, same browser,
 * same viewport, with and without the actual exported EFHC styles. No wallet
 * selected, no proof request, no transaction, no external traffic.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';

export async function verifyOfficialWalletViewport(browser, page, {base,artifacts}) {
  const packageFile=process.env.EFHC_SERWIST_PACKAGE_JSON || fileURLToPath(new URL('../../../frontend/package.json',import.meta.url));
  const {build}=createRequire(packageFile)('esbuild');
  const {outputFiles}=await build({stdin:{contents:`
    import {TonConnectUI} from '@tonconnect/ui';
    const ui=new TonConnectUI({manifestUrl:new URL('tonconnect-manifest.json',location.href).href,widgetRootId:'efhc-wallet-overlay-root',restoreConnection:false,enableAndroidBackHandler:false,uiPreferences:{theme:'DARK'}});
    window.openOfficialWallet=()=>ui.openModal();
    window.closeOfficialWallet=()=>ui.closeModal();
  `,resolveDir:path.dirname(packageFile)},bundle:true,platform:'browser',format:'iife',write:false,define:{'process.env.NODE_ENV':'"production"'}});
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
          return route.fulfill({contentType:'text/html',body:'<!doctype html><html data-reduce-motion="1" data-theme="dark" data-interface-app-mode="user" data-color-theme-id="CT-01"><head><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><style>html,body{margin:0}</style>'+links+'</head><body'+(integrated?' class="efhc-first-paint-body" style="overflow:hidden"':'')+'><div id="__next"></div><div id="efhc-wallet-overlay-root"></div>'+(integrated?'<div class="fixed inset-0 efhc-modal-overlay efhc-user-direct-deposit-portal" data-modal-portal="body" data-modal-reference-layout="deposit" data-interface-app-mode="user" data-color-theme-id="CT-01" role="dialog" aria-modal="true"><div class="efhc-modal efhc-modal-sheet efhc-reference-deposit-dialog"><button type="button">EFHC</button></div></div>':'')+'<script src="wallet-viewport-probe.js"></script></body></html>'});
        }
        return route.continue();
      });
      const read=async(host)=>{
        const probe=await context.newPage();
        try{
          await probe.goto(new URL('wallet-viewport-probe.html?host='+host,base).href,{waitUntil:'load'});
          await probe.waitForFunction(()=>typeof window.openOfficialWallet==='function');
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
          await probe.evaluate(()=>window.closeOfficialWallet());
          await dialog.waitFor({state:'hidden'});
          return rect;
        }finally{await probe.close()}
      };
      const clean=await read('clean');
      const integrated=await read('efhc');
      cases.push({width,height,clean,integrated});
      for(const key of ['x','y','width','height'])assert.ok(Math.abs(clean[key]-integrated[key])<=4,JSON.stringify({width,height,key,clean,integrated}));
    }finally{await context.close()}
  }
  await fs.mkdir(artifacts,{recursive:true});
  await fs.writeFile(path.join(artifacts,'official-wallet-viewport.json'),JSON.stringify(cases,null,2));
  return cases;
}
