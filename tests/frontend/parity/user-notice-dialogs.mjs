/** Computed-style probes using the actual exported React CSS.
 * No wallet connection, transaction, real USER settings mutation or API call.
 * The fixtures reproduce component classes and portal boundaries; they are
 * not a substitute for native Telegram/Android acceptance. */
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import path from 'node:path';
import {readFileSync} from 'node:fs';
const palette=JSON.parse(readFileSync(new URL('../../../frontend/src/design-system/color-theme-registry.json',import.meta.url),'utf8')).themes;
const kinds=[
 ['neutral','data-user-feedback-kind="neutral"'],['error','data-user-feedback-kind="error"'],
 ['history','data-history-state="read-error"'],['info','class="efhc-user-info-block"'],
 ['empty','class="efhc-user-empty-block"'],['game','class="efhc-game-notice"'],
 ['historybank','class="efhc-history-bank-source-warning"'],['network','class="efhc-network-status"'],
 ['tonphase','class="efhc-tonconnect-phase"'],['tontransaction','class="efhc-tonconnect-transaction"'],
 ['depositstatus','class="efhc-direct-deposit_status"'],['withdraw','class="efhc-withdraw-inline-alert"'],
 ['exchange','class="efhc-exchange-helper--warning"'],['pwa','class="efhc-pwa-readonly-card"'],
 ['inline','class="efhc-user-inline-notice"'],['panelpreview','class="efhc-public-panels-preview_empty"'],
 ['panelempty','class="efhc-panels-dashboard-runtime__empty"'],['taskempty','class="efhc-tasks-dashboard-runtime__empty"'],
];
const button='inline-flex items-center justify-center rounded-2xl px-4 py-2 border text-sm font-semibold disabled:opacity-50 disabled:cursor-not-allowed transition active:scale-[0.99] source-button';
const depositMarkup='<div class="efhc-modal efhc-modal-sheet w-full standalone-settings-dialog efhc-reference-dialog efhc-reference-deposit-dialog"><div class="efhc-modal-header source-row" data-modal-drag-handle="true"><div class="efhc-modal-title">Прямое пополнение + EFHC</div><button type="button" class="efhc-modal-close source-button secondary">×</button></div><div class="efhc-modal-body"><div class="efhc-direct-deposit efhc-reference-deposit-form" data-direct-deposit-runtime="efhc-jetton-wallet-reconciliation" data-direct-deposit-kind="efhc-jetton-to-efhcm" data-direct-deposit-label="direct" data-direct-deposit-entry="wallet-page-selection"><label class="efhc-direct-deposit_exchange-title"><span>Введите количество EFHC монет для пополнения</span><div class="efhc-direct-deposit_amount-control"><input type="text" value="100.00000000" data-direct-deposit-amount="efhc-jetton"></div></label><div class="efhc-direct-deposit_summary efhc-reference-deposit-summary" data-direct-deposit-summary="exchange-like"><div><small>Вы получите:</small><strong data-direct-deposit-credit-preview="true">100.00000000 EFHCm</strong></div></div><div class="efhc-direct-deposit_actions source-row"><button type="button" class="'+button+' efhc-btn-primary" data-direct-deposit-action="send-efhc-jetton">Перевести EFHC</button><button type="button" class="'+button+' efhc-btn-secondary secondary" data-direct-deposit-action="cancel">Отмена</button></div></div></div></div>';
export async function verifyUserNoticeDialogs(page,{artifacts}){
 const original=page.viewportSize();
 const deposit=[],notices=[],dismiss=[],weights=[];
 await page.locator('.efhc-independent-shell[data-interface-app-mode="user"]').first().waitFor({state:'attached'});
 try{
  for(const [width,height] of [[320,640],[390,730],[1440,900]]){
   await page.setViewportSize({width,height});
   const rows=await page.evaluate(({themes,markup})=>{
    const root=document.createElement('div');
    root.className='fixed inset-0 efhc-modal-overlay efhc-user-direct-deposit-portal';
    root.dataset.interfaceAppMode='user';root.dataset.modalPortal='body';root.dataset.modalReferenceLayout='deposit';
    root.setAttribute('role','dialog');root.innerHTML=markup;document.body.append(root);
    const result=[];
    try{
     for(const theme of themes){
      root.dataset.colorThemeId=theme.id;
      const sheet=root.firstElementChild,body=sheet.querySelector('.efhc-modal-body'),input=sheet.querySelector('input'),label=sheet.querySelector('label');
      const r=sheet.getBoundingClientRect(),b=body.getBoundingClientRect(),a=input.getBoundingClientRect(),ll=label.getBoundingClientRect(),c=getComputedStyle(input);
      const padding=getComputedStyle(root);
      const available=root.clientWidth-parseFloat(padding.paddingLeft)-parseFloat(padding.paddingRight);
      result.push({theme:theme.id,width:innerWidth,height:innerHeight,sheetWidth:r.width,sheetHeight:r.height,expectedWidth:Math.min(available,390),centerX:Math.abs(r.x+r.width/2-innerWidth/2),centerY:Math.abs(r.y+r.height/2-innerHeight/2),inside:r.left>=0&&r.right<=innerWidth+.5&&r.top>=0&&r.bottom<=innerHeight+.5,bodyOverflow:body.scrollWidth-body.clientWidth,inputWidth:a.width,labelWidth:ll.width,inputX:a.x,labelX:ll.x,inputHeight:a.height,inputBorder:c.borderTopWidth,inputBorderStyle:c.borderTopStyle,inputBackground:c.backgroundColor,sheetBackground:getComputedStyle(sheet).backgroundColor,sheetImage:getComputedStyle(sheet).backgroundImage,stripMaterials:[sheet.querySelector(".efhc-modal-header"),sheet.querySelector(".efhc-direct-deposit_actions")].map(node=>[getComputedStyle(node).backgroundColor,getComputedStyle(node).backgroundImage])});
     }
    }finally{root.remove()}
    return result;
   },{themes:palette,markup:depositMarkup});
   deposit.push(...rows);
  }
  for(const [width,height] of [[320,640],[390,844],[1440,900]]){
   await page.setViewportSize({width,height});
   dismiss.push(...await page.evaluate(({themes})=>{
    const root=document.createElement('div');
    root.className='fixed inset-0 efhc-modal-overlay efhc-user-direct-deposit-portal';
    root.dataset.interfaceAppMode='user';root.dataset.modalPortal='body';root.dataset.modalReferenceLayout='deposit';
    root.innerHTML='<div class="efhc-modal efhc-modal-sheet w-full efhc-reference-deposit-dialog"><div class="efhc-tonconnect-transaction"><div class="efhc-direct-deposit_notice-text">Операция отменена</div><button type="button" class="efhc-tonconnect-dismiss" aria-label="Закрыть">×</button></div></div>';
    document.body.append(root);
    const rows=[];
    try{
     for(const theme of themes){
      root.dataset.colorThemeId=theme.id;
      for(const kind of ['rejected','checking','error']){
       const notice=root.querySelector('.efhc-tonconnect-transaction');
       notice.className='efhc-tonconnect-transaction is-'+kind;
       const label=notice.firstElementChild,button=notice.lastElementChild;
       label.textContent=kind==='rejected'?'Операция отменена':kind==='checking'?'Ожидайте поступления в течение 10 мин.':'Перевод недоступен';
       const a=label.getBoundingClientRect(),b=button.getBoundingClientRect(),n=notice.getBoundingClientRect(),s=getComputedStyle(button);
       rows.push({theme:theme.id,kind,width:innerWidth,right:b.left>=a.right-.5&&b.right<=n.right+.5,hit:button.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)),background:s.backgroundColor,image:s.backgroundImage,shadow:s.boxShadow,border:s.borderTopWidth,buttonWidth:b.width,buttonHeight:b.height,fontWeight:getComputedStyle(label).fontWeight});
      }
     }
    }finally{root.remove()}
    return rows;
   },{themes:palette}));
   weights.push(...await page.evaluate(({themes})=>{
    const root=document.createElement('div');
    root.className='fixed inset-0 efhc-modal-overlay efhc-user-direct-deposit-portal';
    root.dataset.interfaceAppMode='user';root.dataset.modalPortal='body';root.dataset.modalReferenceLayout='deposit';
    root.innerHTML='<div class="efhc-modal efhc-modal-sheet w-full efhc-reference-deposit-dialog"><div class="efhc-tonconnect-transaction"><div class="efhc-direct-deposit_notice-text"></div></div></div>';
    document.body.append(root);
    const rows=[];
    try{
     const notice=root.querySelector('.efhc-tonconnect-transaction'),label=notice.querySelector('.efhc-direct-deposit_notice-text');
     for(const theme of themes){
      root.dataset.colorThemeId=theme.id;
      for(const [kind,copy] of [['signing','Подтвердите операцию в кошельке'],['rejected','Операция отменена'],['checking','Ожидайте поступления в течение 10 мин.'],['error','Перевод недоступен'],['error','Ошибка загрузки']]){
       notice.className='efhc-tonconnect-transaction is-'+kind;
       label.textContent=copy;
       rows.push({theme:theme.id,kind,copy,width:innerWidth,fontWeight:getComputedStyle(label).fontWeight});
      }
     }
    }finally{root.remove()}
    return rows;
   },{themes:palette}));
  }
  await page.setViewportSize({width:390,height:844});
  notices.push(...await page.evaluate(({themes,kinds})=>{
   const shell=document.querySelector('.efhc-independent-shell[data-interface-app-mode="user"]');
   const hosts=[shell],created=[],original=[shell.getAttribute('data-color-theme-id'),shell.getAttribute('data-global-theme-id')];
   for(const cl of ['efhc-user-direct-deposit-portal','efhc-withdraw-ad-overlay']){
    const el=document.createElement('div');el.className='fixed inset-0 efhc-modal-overlay '+cl;
    el.dataset.interfaceAppMode='user';el.dataset.modalPortal='body';
    if(cl==='efhc-user-direct-deposit-portal')el.dataset.modalReferenceLayout='deposit';else el.dataset.modalSurface='withdraw-ad';
    document.body.append(el);hosts.push(el);created.push(el);
   }
   const probes=hosts.map((host,index)=>{
    const box=document.createElement('div');box.dataset.noticeProbeHost=String(index);
    box.innerHTML=kinds.map(([name,attrs])=>'<div data-notice-probe="'+name+'" '+attrs+'><span>Notice</span></div>').join('');
    host.append(box);created.push(box);return box;
   });
   const rows=[];
   try{
    for(const theme of themes){
     for(const host of hosts){host.dataset.colorThemeId=theme.id;host.dataset.globalThemeId=theme.id.slice(3)}
     for(const box of probes)for(const el of box.children){
      const s=getComputedStyle(el);
      rows.push({host:box.dataset.noticeProbeHost,theme:theme.id,kind:el.dataset.noticeProbe,accent:s.getPropertyValue('--efhc-ct-accent').trim().toLowerCase(),expectedAccent:theme.accent.toLowerCase(),background:s.backgroundColor,image:s.backgroundImage,border:s.borderTopWidth,borderStyle:s.borderTopStyle});
     }
    }
   }finally{
    for(const node of created.reverse())node.remove();
    for(const [key,value] of [['data-color-theme-id',original[0]],['data-global-theme-id',original[1]]])if(value===null)shell.removeAttribute(key);else shell.setAttribute(key,value);
   }
   return rows;
  },{themes:palette,kinds}));
 }finally{if(original)await page.setViewportSize(original);await fs.mkdir(artifacts,{recursive:true});await fs.writeFile(path.join(artifacts,'user-notice-dialogs.json'),JSON.stringify({deposit,notices,dismiss,weights},null,2))}
 assert.equal(deposit.length,30);
 for(const row of deposit){
  assert.ok(row.inside&&row.centerX<=2&&row.centerY<=2,JSON.stringify(row));
  assert.ok(Math.abs(row.sheetWidth-row.expectedWidth)<=1&&row.bodyOverflow<=1,JSON.stringify(row));
  assert.ok(Math.abs(row.inputWidth-row.labelWidth)<=1&&Math.abs(row.inputX-row.labelX)<=1,JSON.stringify(row));
  assert.ok(row.inputHeight>=40&&row.inputBorder==='1px'&&row.inputBorderStyle==='solid'&&row.inputBackground!=='rgba(0, 0, 0, 0)',JSON.stringify(row));
  assert.equal(row.sheetBackground,'rgb(16, 19, 25)',JSON.stringify(row));
  assert.equal(row.sheetImage,'none',JSON.stringify(row));
  for(const material of row.stripMaterials) assert.deepEqual(material,['rgba(0, 0, 0, 0)','none'],JSON.stringify(row));
 }
 assert.equal(dismiss.length,90);
 for(const row of dismiss){
  assert.ok(row.right&&row.hit,JSON.stringify(row));
  assert.equal(row.background,'rgba(0, 0, 0, 0)',JSON.stringify(row));
  assert.equal(row.image,'none',JSON.stringify(row));
  assert.equal(row.shadow,'none',JSON.stringify(row));
  assert.equal(row.border,'0px',JSON.stringify(row));
  assert.equal(row.fontWeight,'400',JSON.stringify(row));
  assert.ok(row.buttonWidth>=44&&row.buttonHeight>=44,JSON.stringify(row));
 }
 console.log('USER_DIRECT_DEPOSIT_DISMISS_COMPUTED_PASS cases='+dismiss.length);
 assert.equal(weights.length,150);
 for(const row of weights)assert.equal(row.fontWeight,'400',JSON.stringify(row));
 console.log('USER_DIRECT_DEPOSIT_NOTICE_WEIGHT_PASS cases='+weights.length);
 assert.equal(notices.length,540);
 for(const row of notices){
  assert.equal(row.accent,row.expectedAccent,JSON.stringify(row));
  assert.equal(row.background,'rgba(0, 0, 0, 0)',JSON.stringify(row));
  assert.equal(row.image,'none',JSON.stringify(row));
  assert.equal(row.border,'1px',JSON.stringify(row));
  assert.equal(row.borderStyle,'solid',JSON.stringify(row));
 }
 console.log('USER_DIRECT_DEPOSIT_COMPUTED_PASS cases='+deposit.length);
 console.log('USER_NOTICE_MATERIAL_COMPUTED_PASS cases='+notices.length);
 return {deposit,notices};
}
