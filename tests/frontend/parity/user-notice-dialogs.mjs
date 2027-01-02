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
 const deposit=[],notices=[],surfaces=[],floating=[],recovery=[],shortNotices=[];
 await page.locator('.efhc-independent-shell[data-interface-app-mode="user"]').first().waitFor({state:'attached'});
 try{
  // Actual short notice portal shape, independent of the financial/full-dialog fixtures.
  for(const [width,height] of [[320,640],[390,730],[1440,900]]){
   await page.setViewportSize({width,height});
   shortNotices.push(...await page.evaluate(({themes})=>{
    const root=document.createElement('div');
    root.className='fixed inset-0 efhc-modal-overlay efhc-user-direct-deposit-portal';
    Object.assign(root.dataset,{modalPortal:'body',modalSurface:'task-ad',modalPresentation:'short-notice',interfaceAppMode:'user'});
    root.setAttribute('role','dialog');
    root.innerHTML='<div class="efhc-modal efhc-modal-sheet w-full"><div class="efhc-modal-body"><div class="efhc-short-notice-message" role="alert">Реклама сейчас недоступна. Попробуйте позже.</div></div></div>';
    document.body.append(root);
    const sheet=root.firstElementChild, message=sheet.querySelector('[role="alert"]');
    const rows=[];
    try{
     for(const theme of themes){
      root.dataset.colorThemeId=theme.id;
      const swatch=document.createElement('span');
      swatch.style.cssText='border:1px solid rgba(var(--efhc-ct-accent-rgb),.24);background:color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%)';
      root.append(swatch);
      const expected=getComputedStyle(swatch),actual=getComputedStyle(sheet),text=getComputedStyle(message),r=sheet.getBoundingClientRect();
      rows.push({ct:theme.id,width:innerWidth,height:innerHeight,widthPx:r.width,heightPx:r.height,centerX:Math.abs(r.x+r.width/2-innerWidth/2),centerY:Math.abs(r.y+r.height/2-innerHeight/2),inside:r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight,overflow:message.scrollWidth-message.clientWidth,ink:text.color,weight:text.fontWeight,background:actual.backgroundColor,expectedBackground:expected.backgroundColor,border:actual.borderTopColor,expectedBorder:expected.borderTopColor,borderWidth:actual.borderTopWidth,buttons:sheet.querySelectorAll('button,.efhc-modal-header').length});
      swatch.remove();
     }
    }finally{root.remove();}
    return rows;
   },{themes:palette}));
  }
  await page.setViewportSize({width:390,height:730});
  const modalRows=await page.evaluate(()=>{
   const rootStyle=document.documentElement.style;
   const prior=rootStyle.getPropertyValue('--tg-viewport-stable-height');
   const priority=rootStyle.getPropertyPriority('--tg-viewport-stable-height');
   rootStyle.setProperty('--tg-viewport-stable-height','32px','important');
   const result=[];
   try{
    for(const surface of ['user','admin-vip','admin-withdraw']){
     const admin=surface!=='user';
     const shell=document.createElement('div');
     if(admin){shell.className='efhc-independent-shell';shell.dataset.interfaceAppMode='admin';shell.style.display='none';document.body.append(shell);}
     const overlay=document.createElement('div');
     overlay.className='fixed inset-0 efhc-modal-overlay';overlay.dataset.modalPortal='body';overlay.setAttribute('role','dialog');
     if(surface==='admin-withdraw')overlay.dataset.modalSurface='admin-withdraw-decision';
     const marker=surface==='admin-vip'?'data-admin-vip-decision-modal=""':surface==='admin-withdraw'?'data-withdraw-decision-modal=""':'';
     overlay.innerHTML='<div class="efhc-modal efhc-modal-sheet w-full"><div class="efhc-modal-header"><div class="efhc-modal-title">Заявка</div><button class="efhc-modal-close">×</button></div><div class="efhc-modal-body"><div '+marker+' style="min-height:100px"><p>Данные заявки</p><button>Действие</button></div></div></div>';
     document.body.append(overlay);
     try{
      const sheet=overlay.firstElementChild,body=sheet.querySelector('.efhc-modal-body');
      const b=body.getBoundingClientRect(),s=sheet.getBoundingClientRect();
      result.push({surface,bodyHeight:b.height,sheetHeight:s.height,inside:s.top>=-1&&s.bottom<=innerHeight+1});
     }finally{overlay.remove();shell.remove();}
    }
   }finally{if(prior)rootStyle.setProperty('--tg-viewport-stable-height',prior,priority);else rootStyle.removeProperty('--tg-viewport-stable-height');}
   return result;
  });
  for(const row of modalRows){assert.ok(row.bodyHeight>=95 && row.sheetHeight>row.bodyHeight && row.inside,JSON.stringify(row));}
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
      const summary=getComputedStyle(sheet.querySelector('[data-direct-deposit-summary="exchange-like"]'));
      const probe=document.createElement('span');
      probe.style.borderTopColor='rgba(var(--efhc-ct-accent-rgb), .30)';
      root.append(probe);
      const expectedLine=getComputedStyle(probe).borderTopColor;
      probe.style.setProperty("background-color","color-mix(in srgb,#000000 95%,"+theme.accent+" 5%)","important");
      const expectedSheet=getComputedStyle(probe).backgroundColor;
      probe.remove();
      const available=root.clientWidth-parseFloat(padding.paddingLeft)-parseFloat(padding.paddingRight);
      result.push({theme:theme.id,width:innerWidth,height:innerHeight,sheetWidth:r.width,sheetHeight:r.height,expectedWidth:Math.min(available,390),centerX:Math.abs(r.x+r.width/2-innerWidth/2),centerY:Math.abs(r.y+r.height/2-innerHeight/2),inside:r.left>=0&&r.right<=innerWidth+.5&&r.top>=0&&r.bottom<=innerHeight+.5,bodyOverflow:body.scrollWidth-body.clientWidth,inputWidth:a.width,labelWidth:ll.width,inputX:a.x,labelX:ll.x,inputHeight:a.height,inputBorder:c.borderTopWidth,inputBorderStyle:c.borderTopStyle,inputBackground:c.backgroundColor,sheetBackground:getComputedStyle(sheet).backgroundColor,expectedSheet,sheetImage:getComputedStyle(sheet).backgroundImage,summaryLines:[summary.borderTopWidth,summary.borderBottomWidth,summary.borderTopColor,summary.borderBottomColor,expectedLine],stripMaterials:[sheet.querySelector(".efhc-modal-header"),sheet.querySelector(".efhc-direct-deposit_actions")].map(node=>[getComputedStyle(node).backgroundColor,getComputedStyle(node).backgroundImage])});
     }
    }finally{root.remove()}
    return result;
   },{themes:palette,markup:depositMarkup});
   deposit.push(...rows);
  }
  await page.setViewportSize({width:390,height:844});
  const confirmations=await page.evaluate(({themes,markup})=>{
    const box=document.createElement("div");
    box.className="efhc-modal-overlay efhc-user-direct-deposit-portal";
    Object.assign(box.dataset,{modalPortal:"body",modalSurface:"confirmation",interfaceAppMode:"user"});
    box.innerHTML='<div class="efhc-modal efhc-modal-sheet"><div class="efhc-modal-header"><button class="efhc-modal-close">×</button></div><div class="efhc-modal-body"><div class="efhc-confirmation-actions"><button>Отмена</button><button>Подтвердить</button></div></div></div>';
    document.body.append(box);
    const swatch=document.createElement("span");
    document.body.append(swatch);
    const expected=(accent,pct,alpha)=>{
      const mix="color-mix(in srgb,#000000 "+(100-pct)+"%,"+accent+" "+pct+"%)";
      swatch.style.setProperty("background-color",alpha===100?mix:"color-mix(in srgb,"+mix+" "+alpha+"%,transparent)","important");
      return getComputedStyle(swatch).backgroundColor;
    };
    const paint=x=>getComputedStyle(x).backgroundColor;
    const rows=[];
    try{
      for(const theme of themes){
        box.dataset.colorThemeId=theme.id;
        for(const type of ["user-panels","user-exchange","user"]){
          box.dataset.confirmationStyle=type;
          const expectedControl=type==="user"?expected(theme.accent,5,100):"rgba(0, 0, 0, 0)";
          rows.push({ct:theme.id,type,layer:paint(box.firstElementChild),wanted:expected(theme.accent,5,100),
            head:paint(box.querySelector(".efhc-modal-header")),wantedHead:expected(theme.accent,5,86),
            controls:[...box.querySelectorAll("button")].map(paint),expectedControl});
        }
      }
    } finally{box.remove();swatch.remove();}
    return rows;
  },{themes:palette,markup:depositMarkup});
  for(const x of confirmations){
    assert.equal(x.layer,x.wanted,JSON.stringify(x));
    assert.equal(x.head,x.wantedHead,JSON.stringify(x));
    assert.deepEqual(x.controls,[x.expectedControl,x.expectedControl,x.expectedControl],JSON.stringify(x));
  }
  assert.equal(confirmations.length,30);
  console.log("USER_CONFIRMATION_PALETTE_PASS cases="+confirmations.length);
  surfaces.push(...await page.evaluate(({themes,button})=>{
    const fixture=document.createElement('div');
    fixture.className='efhc-independent-shell';
    fixture.dataset.interfaceAppMode='user';
    fixture.dataset.themePageRoute='/withdraw';
    fixture.innerHTML='<main id="efhc-main-content"><section class="efhc-withdraw-shell" data-wd="WD-01"><button class="'+button+' efhc-btn-primary" data-withdraw-action="create">Создать заявку</button><div class="efhc-withdraw-inline-alert">Ошибка</div><div class="efhc-field-feedback"><span id="efhc-withdraw-amount-helper" data-field-feedback-text="">Лимит</span></div><div class="efhc-withdraw-request-history-item"><span class="efhc-history-bank-operation-value"><em data-status-kind="pending">В обработке</em><em data-status-kind="done">Выплачено</em></span></div></section><div class="efhc-user-toast">Вывод</div><section id="panelsPortfolioPage"><div class="efhc-panels-card-surface"><article class="efhc-panel-tile" data-panel-card="active"></article><article class="efhc-panel-tile" data-panel-card="archive"></article></div></section></main>';
    const activation=document.createElement('div');
    activation.className='efhc-modal-overlay efhc-user-direct-deposit-portal';
    Object.assign(activation.dataset,{modalPortal:'body',modalSurface:'confirmation',confirmationStyle:'user-panels',interfaceAppMode:'user'});
    activation.innerHTML='<div class="efhc-modal efhc-modal-sheet"><div class="efhc-modal-header"><button class="efhc-modal-close">×</button></div><div class="efhc-modal-body"><div class="efhc-confirmation-actions"><button>Отмена</button><button>Активировать</button></div></div></div>';
    document.body.append(fixture,activation);
    const paint=node=>{const a=getComputedStyle(node);return [a.backgroundColor,a.backgroundImage];};
    const sample=(host,value)=>{const node=document.createElement('div');node.style.backgroundColor=value;host.append(node);const result=paint(node)[0];node.remove();return result;};
    try{return themes.map(theme=>{
      for(const host of [fixture,activation]){host.dataset.colorThemeId=theme.id;host.dataset.globalThemeId=theme.id.slice(3);}
      const submit=fixture.querySelector('[data-withdraw-action="create"]');
      // Sample the settled authored states, not an interpolated transition frame.
      submit.style.transition='none';
      submit.disabled=false;
      const enabled=paint(submit), enabledOpacity=getComputedStyle(submit).opacity;
      submit.disabled=true;
      const disabled=paint(submit), disabledOpacity=getComputedStyle(submit).opacity;
      const {borderTopWidth,borderTopColor,boxShadow}=getComputedStyle(activation.firstElementChild);
      const expectedBorder=sample(activation,'rgba(var(--efhc-ct-accent-rgb), .30)');
      return {id:theme.id,enabled,disabled,enabledOpacity,disabledOpacity,
        statuses:[...fixture.querySelectorAll(".efhc-withdraw-request-history-item em")].map(el=>{const s=getComputedStyle(el);return [s.color,s.fontWeight];}),
        expectedEnabled:sample(submit.parentElement,'color-mix(in srgb,#000000 95%,'+theme.accent+' 5%)'),
        expectedDisabled:sample(submit.parentElement,'color-mix(in srgb,#000000 95%,'+theme.accent+' 5%)'),
        inline:paint(fixture.querySelector('.efhc-withdraw-inline-alert')),
        amountHelper:paint(fixture.querySelector('#efhc-withdraw-amount-helper')),
        amountHelperBorder:getComputedStyle(fixture.querySelector('#efhc-withdraw-amount-helper')).borderTopWidth,
        expectedInline:sample(submit.parentElement,'color-mix(in srgb,#000000 95%,'+theme.accent+' 5%)'),
        toast:paint(fixture.querySelector('.efhc-user-toast')),
        expectedToast:sample(fixture,'color-mix(in srgb,#000000 95%,'+theme.accent+' 5%)'),
        tiles:[...fixture.querySelectorAll('.efhc-panel-tile')].map(paint),
        activation:[borderTopWidth,borderTopColor,boxShadow,expectedBorder],
        buttons:[...activation.querySelectorAll('button')].map(el=>{const css=getComputedStyle(el);return [...paint(el),css.borderTopWidth,css.borderTopColor,css.boxShadow];})};
    });}finally{activation.remove();fixture.remove();}
  },{themes:palette,button}));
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
   const sample=document.createElement("span");shell.append(sample);created.push(sample);
   try{
    for(const theme of themes){
     sample.style.backgroundColor="color-mix(in srgb,#000000 95%,"+theme.accent+" 5%)";
     const expectedOpaqueCardBackground=getComputedStyle(sample).backgroundColor;
     for(const host of hosts){host.dataset.colorThemeId=theme.id;host.dataset.globalThemeId=theme.id.slice(3)}
     for(const box of probes){
      const swatch=document.createElement("span");
      swatch.style.borderColor="var(--efhc-ct-border)";
      box.parentElement.append(swatch);
      const expectedFrame=getComputedStyle(swatch).borderTopColor;
      swatch.remove();
      for(const el of box.children){
       const s=getComputedStyle(el);
       // Explicit error feedback is framed in both the USER shell and its CT portals.
       // Withdrawal's inline alert and history read-error cards use the same material in the shell only.
       // The non-error generic notices and synthetic portal history/withdraw roles stay transparent.
       const errorCard=el.dataset.noticeProbe==="error" ||
         (box.dataset.noticeProbeHost==="0"&&["history","withdraw"].includes(el.dataset.noticeProbe));
       const sides=["Top","Right","Bottom","Left"];
       rows.push({expectedBackground:errorCard?expectedOpaqueCardBackground:"rgba(0, 0, 0, 0)",host:box.dataset.noticeProbeHost,theme:theme.id,kind:el.dataset.noticeProbe,accent:s.getPropertyValue('--efhc-ct-accent').trim().toLowerCase(),expectedAccent:theme.accent.toLowerCase(),background:s.backgroundColor,image:s.backgroundImage,borders:sides.map(side=>s["border"+side+"Width"]),borderStyles:sides.map(side=>s["border"+side+"Style"]),frames:sides.map(side=>s["border"+side+"Color"]),expectedFrame,shadow:s.boxShadow,filter:s.filter});
      }
     }
    }
   }finally{
    for(const node of created.reverse())node.remove();
    for(const [key,value] of [['data-color-theme-id',original[0]],['data-global-theme-id',original[1]]])if(value===null)shell.removeAttribute(key);else shell.setAttribute(key,value);
   }
   return rows;
  },{themes:palette,kinds}));
  floating.push(...await page.evaluate(themes=>{
    const old=document.querySelector('.efhc-independent-shell[data-interface-app-mode="user"]');
    const results=[];
    const host=document.createElement("div");host.className='efhc-independent-shell';host.dataset.interfaceAppMode='user';
    host.innerHTML=['success','info','error','receipt'].map(kind=>'<div class="efhc-user-toast" data-toast-kind="'+(kind==='receipt'?'success':kind)+'" '+(kind==='receipt'?'data-toast-frame="theme-border"':'')+'><span class="efhc-user-toast-icon">✓</span><span class="efhc-user-toast-message">Notice</span><button class="efhc-user-toast-close">×</button></div>').join('');
    const swatch=document.createElement("span");host.append(swatch);old.parentElement.append(host);
    const frame=n=>{const s=getComputedStyle(n);return ["Top","Right","Bottom","Left"].map(side=>[s["border"+side+"Width"],s["border"+side+"Style"],s["border"+side+"Color"],s.boxShadow,s.filter]);};
    try{
      for(const theme of themes){
        host.dataset.colorThemeId=theme.id;host.dataset.globalThemeId=theme.id.slice(3);
        swatch.style.borderColor="var(--efhc-ct-border)";
        const expected=getComputedStyle(swatch).borderTopColor;
        for(const toast of host.querySelectorAll(".efhc-user-toast"))results.push({theme:theme.id,kind:toast.dataset.toastKind,expected,toast:frame(toast),close:frame(toast.querySelector("button"))});
      }
    }finally{host.remove();}
    return results;
  },palette));
  // Style-only fixture of the exact rare pagination/recovery component markup.
  // No requests or simulated successful operations; measure the emitted CSS.
  recovery.push(...await page.evaluate(({themes,button})=>{
    const old=document.querySelector('.efhc-independent-shell[data-interface-app-mode="user"]');
    const host=document.createElement('div');
    host.className='efhc-independent-shell efhc-frontend-shell';
    Object.assign(host.dataset,{interfaceAppMode:'user',publicShellRoute:'public',efhcSourceStyles:'true'});
    old.parentElement.append(host);
    const primary=button.replace(' source-button','')+' efhc-btn-primary';
    const secondary=button.replace(' source-button','')+' efhc-btn-secondary';
    const buttonMarkup=(cls,marker,name)=>'<button type="button" class="'+cls+'" '+marker+'>'+name+'</button>';
    const setups=[
      {route:'/referrals/my',name:'referrals-my',mark:'<section class="efhc-referrals-shell efhc-referrals-my-page" data-rg="RG-01" data-referrals-my-route="/referrals/my"><div data-referrals-inline-list="active">'+buttonMarkup(primary,'data-referrals-load-more="true"','Загрузить ещё')+'</div></section>'},
      {route:'/exchange',name:'exchange',mark:'<section class="efhc-exchange-shell"><div class="efhc-card efhc-exchange-card-variant">'+buttonMarkup(secondary,'data-exchange-recovery-action="refresh"','Обновить')+'</div>'+buttonMarkup(secondary,'data-exchange-recovery-action="withdraw"','Вывод')+'</section>'},
    ];
    const rows=[];
    try {
      for(const theme of themes){
        host.dataset.colorThemeId=theme.id;host.dataset.globalThemeId=theme.id.slice(3);
        for(const setup of setups){
          host.dataset.themePageRoute=setup.route;
          host.innerHTML='<main id="efhc-main-content">'+setup.mark+'</main>';
          const swatch=document.createElement('span');
          swatch.style.cssText='border:1px solid rgba(var(--efhc-ct-accent-rgb),.31);background-color:var(--efhc-user-soft-inset,color-mix(in srgb,#000000 95%,var(--efhc-ct-accent) 5%))';
          host.append(swatch);
          const target=getComputedStyle(swatch);
          for(const node of host.querySelectorAll('button')){
            const css=getComputedStyle(node),sides=['Top','Right','Bottom','Left'];
            rows.push({theme:theme.id,group:setup.name,action:node.textContent,background:css.backgroundColor,expectedBackground:target.backgroundColor,image:css.backgroundImage,expectedRim:target.borderTopColor,frames:sides.map(side=>[css['border'+side+'Width'],css['border'+side+'Style'],css['border'+side+'Color']])});
          }
        }
      }
    }finally{host.remove();}
    return rows;
  },{themes:palette,button}));
 }finally{if(original)await page.setViewportSize(original);await fs.mkdir(artifacts,{recursive:true});await fs.writeFile(path.join(artifacts,'user-notice-dialogs.json'),JSON.stringify({deposit,notices,surfaces,floating,recovery,shortNotices},null,2))}
 assert.equal(shortNotices.length,30);
 for(const row of shortNotices){
  assert.ok(row.inside&&row.centerX<=2&&row.centerY<=2&&row.heightPx<150&&row.widthPx<=352&&row.overflow<=1,JSON.stringify(row));
  assert.deepEqual([row.background,row.border,row.borderWidth,row.ink,row.weight,row.buttons],[row.expectedBackground,row.expectedBorder,'1px','rgb(255, 255, 255)','400',0],JSON.stringify(row));
 }
 console.log('USER_SHORT_NOTICE_COMPUTED_PASS cases='+shortNotices.length);
 assert.equal(deposit.length,30);
 for(const row of deposit){
  assert.ok(row.inside&&row.centerX<=2&&row.centerY<=2,JSON.stringify(row));
  assert.ok(Math.abs(row.sheetWidth-row.expectedWidth)<=1&&row.bodyOverflow<=1,JSON.stringify(row));
  assert.ok(Math.abs(row.inputWidth-row.labelWidth)<=1&&Math.abs(row.inputX-row.labelX)<=1,JSON.stringify(row));
  assert.ok(row.inputHeight>=40&&row.inputBorder==='1px'&&row.inputBorderStyle==='solid'&&row.inputBackground!=='rgba(0, 0, 0, 0)',JSON.stringify(row));
  assert.equal(row.sheetBackground,row.expectedSheet,JSON.stringify(row));
  assert.equal(row.sheetImage,'none',JSON.stringify(row));
  assert.deepEqual(row.summaryLines.slice(0,4),['1px','1px',row.summaryLines[4],row.summaryLines[4]],JSON.stringify(row));
  assert.notEqual(row.summaryLines[4],'rgba(0, 0, 0, 0)',JSON.stringify(row));
  for(const material of row.stripMaterials) assert.deepEqual(material,['rgba(0, 0, 0, 0)','none'],JSON.stringify(row));
 }
 assert.equal(notices.length,540);
 for(const row of notices){
  assert.equal(row.accent,row.expectedAccent,JSON.stringify(row));
  assert.equal(row.background,row.expectedBackground,JSON.stringify(row));
  assert.equal(row.image,'none',JSON.stringify(row));
  assert.deepEqual(row.borders,Array(4).fill('1px'),JSON.stringify(row));
  assert.deepEqual(row.borderStyles,Array(4).fill('solid'),JSON.stringify(row));
  assert.deepEqual(row.frames,Array(4).fill(row.expectedFrame),JSON.stringify(row));
  assert.deepEqual([row.shadow,row.filter],['none','none'],JSON.stringify(row));
 }
 assert.equal(floating.length,40);
 for(const row of floating){
  const expected=['1px','solid',row.expected,'none','none'];
  assert.deepEqual(row.toast,Array(4).fill(expected),JSON.stringify(row));
  assert.deepEqual(row.close,Array(4).fill(expected),JSON.stringify(row));
 }
 assert.equal(new Set(floating.filter(x=>x.kind==='info').map(x=>x.expected)).size,10);
 assert.equal(surfaces.length,10);
 for(const row of surfaces){
  assert.deepEqual(row.statuses,[['rgb(207, 186, 130)','400'],['rgb(155, 231, 190)','400']],JSON.stringify(row));
  assert.deepEqual(row.enabled,[row.expectedEnabled,'none'],JSON.stringify(row));
  assert.deepEqual(row.disabled,[row.expectedDisabled,'none'],JSON.stringify(row));
  assert.equal(row.expectedEnabled,row.expectedDisabled,JSON.stringify(row));
  assert.ok(Number(row.disabledOpacity)<Number(row.enabledOpacity),JSON.stringify(row));
  for(const expected of [row.expectedEnabled,row.expectedDisabled,row.expectedInline,row.expectedToast])assert.notEqual(expected,'rgba(0, 0, 0, 0)',JSON.stringify(row));
  assert.deepEqual(row.toast,[row.expectedToast,'none'],JSON.stringify(row));
  assert.deepEqual(row.inline,[row.expectedInline,'none'],JSON.stringify(row));
  assert.deepEqual(row.amountHelper,['rgba(0, 0, 0, 0)','none'],JSON.stringify(row));
  assert.equal(row.amountHelperBorder,'0px',JSON.stringify(row));
  for(const t of row.tiles)assert.deepEqual(t,['rgba(0, 0, 0, 0)','none'],JSON.stringify(row));
  assert.deepEqual(row.activation.slice(0,3),['1px',row.activation[3],'none'],JSON.stringify(row));
  assert.equal(row.buttons.length,3);
  for(const b of row.buttons)assert.deepEqual(b,['rgba(0, 0, 0, 0)','none','1px',row.activation[3],'none'],JSON.stringify(row));
 }
 assert.equal(recovery.length,30);
 for(const row of recovery){
  assert.equal(row.background,row.expectedBackground,JSON.stringify(row));
  assert.equal(row.image,'none',JSON.stringify(row));
  assert.deepEqual(row.frames,Array(4).fill(['1px','solid',row.expectedRim]),JSON.stringify(row));
 }
 console.log('USER_RECOVERY_AND_PAGINATION_FRAME_PASS cases='+recovery.length);
 console.log('USER_DIRECT_DEPOSIT_COMPUTED_PASS cases='+deposit.length);
 console.log('USER_NOTICE_MATERIAL_COMPUTED_PASS cases='+notices.length);
 console.log('USER_FLOATING_NOTICE_FRAME_PASS cases='+floating.length);
 return {deposit,notices};
}
