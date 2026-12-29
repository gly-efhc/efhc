import assert from "node:assert/strict";

// Local static build only. No live credentials, external request, or write.
export async function verifyAdminPanelCardParity({browser, base, settingsKey, ownerCacheKey, authSessionKey}) {
  const origin = new URL(base).origin;
  const owner = "0000000042", admin = "0000000043";
  const activation = "2026-12-01T01:02:03Z";
  const completion = "2026-12-15T04:05:06Z";
  const expiry = "2027-06-01T07:08:09Z";
  const common = {global_id:owner, activated_at:activation, created_at:activation,
    base_gen_per_sec:"0.00000692", generated_kwh:"123.45678901"};
  const active = {...common,id:"1",public_id:"PNL-00000001",is_active:true,
    expires_at:expiry,archived_at:null,remaining_seconds:86423};
  const archive = {...common,id:"2",public_id:"PNL-00000002",is_active:false,
    expires_at:completion,archived_at:completion,remaining_seconds:0};
  const now = Date.now();
  const pageData = item => ({items:[item],next_cursor:null,server_now_utc:new Date(now).toISOString()});
  const snapshot = {
    profile:{global_id:owner,username:"Local Owner",is_vip:false,has_activ:true,
      main_balance:"0.00000000",bonus_balance:"0.00000000",available_kwh:"0.00000000",
      total_generated_kwh:"123.45678901",gen_per_sec_base:"0.00000692",gen_per_sec_vip:"0.00000741"},
    panels:{active_count:1,total_generated_by_panels:"123.45678901",nearest_expire_at:expiry},
    exchange_preview:{ok:true,available_kwh:"0.00000000",max_exchangeable_kwh:"0.00000000",
      rate_kwh_to_efhc:"1.00000000",detail:""},
    meta:{server_now_iso:new Date(now).toISOString(),gen_per_sec_effective:"0.00000692",
      next_scheduler_eta_sec:0,fallback_task_id:null},
  };
  async function fixture(ct, role) {
    const context = await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    const who = role==="admin" ? admin : owner;
    await context.route("**/*",r=>{
      const req=r.request(), url=new URL(req.url());
      const verb=req.method(), api=url.pathname.replace(/\/$/,"");
      const headers={"access-control-allow-origin":origin,"access-control-allow-credentials":"true",
        "access-control-allow-methods":"GET,HEAD,OPTIONS","access-control-allow-headers":req.headers()["access-control-request-headers"]||"*"};
      if(verb==="OPTIONS")return r.fulfill({status:204,headers});
      if(!["GET","HEAD"].includes(verb))return r.abort();
      if(req.resourceType()==="fetch"||req.resourceType()==="xhr"){
        if(/\/api\/auth\/session$/.test(api))return r.fulfill({status:200,headers,json:{global_id:who,provider:"telegram",roles:role==="admin"?["superadmin"]:[]}});
        if(/\/api\/admin\/access$/.test(api))return r.fulfill(role==="admin"
          ?{status:200,headers,json:{global_id:who,role:"SuperAdmin"}}
          :{status:403,headers,json:{detail:"denied"}});
        if(role==="admin"&&/\/api\/admin\/panels$/.test(api))return r.fulfill({status:200,headers,json:{ok:true,items:[active,archive],next_cursor:null}});
        if(role==="user"&&/\/api\/panels\/active$/.test(api))return r.fulfill({status:200,headers,json:pageData(active)});
        if(role==="user"&&/\/api\/panels\/archive$/.test(api))return r.fulfill({status:200,headers,json:pageData(archive)});
      }
      return url.origin===origin ? r.continue() : r.abort();
    });
    await context.addInitScript(({role,ct,who,owner,settingsKey,ownerCacheKey,authSessionKey,snapshot,activeData,archiveData,now})=>{
      const prefs=JSON.stringify({interface_settings_version:4,rank_catalog_revision:2,lang:"ru",
        settings_owner:who,color_theme_id:ct,global_theme_id:ct.slice(3),interface_variants:{PC:"PC-05"},
        music_enabled:false,square_theme_restore:ct==="CT-02"?{}:null});
      for(const key of [settingsKey,settingsKey+":"+who,"EFHC_DEVICE_VIEW_PREFERENCES"])localStorage.setItem(key,prefs);
      sessionStorage.setItem(settingsKey,prefs);
      if(role==="user"){
        const entries=[{key:["syncSnapshot",owner],data:snapshot,updatedAt:now},
          {key:["panels",owner,"list","active","oldest"],data:{pages:[activeData],pageParams:[null]},updatedAt:now},
          {key:["panels",owner,"list","archive","oldest"],data:{pages:[archiveData],pageParams:[null]},updatedAt:now}];
        const cached=JSON.stringify({owner,lastHumanVisitAt:now,entries});
        sessionStorage.setItem("efhc:resolved-display-owner",JSON.stringify({global_id:owner,principal:"browser"}));
        sessionStorage.setItem(ownerCacheKey,cached);localStorage.setItem(ownerCacheKey+":"+owner,cached);
        Object.defineProperty(navigator,"onLine",{configurable:true,get:()=>false});
      }else{
        sessionStorage.setItem(authSessionKey,JSON.stringify({access_token:"A".repeat(48),token_type:"Bearer",
          expires_at:new Date(now+3600000).toISOString()}));
        window.__EFHC_ADMIN_PROOF_PATH__="/admin/panels";
      }
    },{role,ct,who,owner,settingsKey,ownerCacheKey,authSessionKey,snapshot,activeData:pageData(active),archiveData:pageData(archive),now});
    return context;
  }
  const inspect = locator => locator.evaluate(card=>{
    const css=n=>getComputedStyle(n), rect=n=>n.getBoundingClientRect();
    const field=name=>card.querySelector(`[data-panel-card-field="${name}"]`);
    const metricNames=["activated-at","deactivated-at","generated-kwh","remaining-countdown"];
    const visibleText=n=>n.querySelector("[data-portfolio-fit-text]")?.textContent??n.textContent;
    const measurements=[...card.querySelectorAll("[data-portfolio-fit]")];
    const previous=measurements.map(n=>n.style.fontSize);
    let font;
    // Compare the actual delivered nominal typography, independent of how much
    // each real half-width field needs to shrink its own text at 320px.
    try{
      measurements.forEach(n=>n.style.removeProperty("font-size"));
      font=metricNames.map(name=>{
        const nodes=[...field(name).querySelectorAll("[data-portfolio-fit]")];
        return nodes.map(n=>[css(n).fontSize,css(n).fontWeight,css(n).color]);
      });
    }finally{measurements.forEach((n,i)=>n.style.fontSize=previous[i]);}
    const group=field("date-range"),stats=card.querySelector('[data-panel-card-contract="date-countdown"]');
    const badge=card.querySelector(".efhc-panel-activ-status");
    return {
      font, padding:css(card).paddingTop, headGap:css(field("panel-id")).gap,
      gap:css(group).columnGap, margin:css(group).marginTop,
      twoCols:rect(field("activated-at")).right<=rect(field("deactivated-at")).left+1
        && rect(field("generated-kwh")).right<=rect(field("remaining-countdown")).left+1,
      values:metricNames.map(name=>[...field(name).querySelectorAll("[data-portfolio-fit]")].map(visibleText)),
      header:[...field("panel-id").querySelectorAll("[data-portfolio-fit]")].map(visibleText),
      badge:{color:css(badge).color,font:css(badge).fontSize,weight:css(badge).fontWeight,active:badge.dataset.active},
      backgrounds:[css(card).backgroundImage,css(group).backgroundImage,css(stats).backgroundImage],
      fit:rect(card).right<=innerWidth+1&&rect(card).left>=-1,
      live:field("remaining-countdown").dataset.panelCountdownLive??null,
      controls:card.querySelectorAll("button,a,input").length,
    };
  });
  let verified=0;
  for(let i=1;i<=10;i++){
    const ct="CT-"+String(i).padStart(2,"0");
    const users=await fixture(ct,"user"), admins=await fixture(ct,"admin");
    try{
      const u=await users.newPage(), a=await admins.newPage();
      await u.goto(base+"panels/portfolio/",{waitUntil:"domcontentloaded",timeout:25000});
      await u.waitForFunction(id=>document.documentElement.dataset.colorThemeId===id,ct);
      const surface=u.locator('.efhc-panels-card-surface[data-pc="PC-05"]');
      await surface.waitFor({state:"visible"});
      await a.goto(base+"admin/panels/",{waitUntil:"domcontentloaded",timeout:25000});
      await a.waitForFunction(id=>document.documentElement.dataset.adminActiveColorThemeId===id,ct);
      const input=a.locator('[data-admin-panels-flat-form] input');
      await input.fill(owner);
      await a.locator('[data-admin-panels-flat-form] button[type="submit"]').click();
      const adminCards=a.locator('[data-admin-panel-search-card][data-admin-panel-template="PC-05"]');
      await adminCards.first().waitFor({state:"visible"});
      assert.equal(await adminCards.count(),2,ct+" scoped search");
      for(const width of [320,390]){
        await u.setViewportSize({width,height:844});await a.setViewportSize({width,height:844});
        const count=await a.locator("[data-admin-panels-search-result]").evaluate(n=>{
          const [label,value]=n.children;return [label.textContent,value.textContent,label.getBoundingClientRect().left<value.getBoundingClientRect().left,getComputedStyle(n).borderTopWidth];
        });
        assert.deepEqual(count,["Найдено","2",true,"0px"]);
        for(const status of ["active","archive"]){
          await u.locator(`[data-panels-tab-button="${status}"]`).click();
          const userCard=surface.locator(`[data-panel-card="${status}"]`).first();
          const adminCard=a.locator(`[data-admin-panel-search-card][data-panel-card="${status}"]`).first();
          await userCard.waitFor({state:"visible"});
          const [reference,actual]=await Promise.all([inspect(userCard),inspect(adminCard)]);
          assert.deepEqual(actual.font,reference.font,ct+" "+width+" "+status+" real PC05 typography");
          assert.deepEqual([actual.padding,actual.headGap,actual.gap,actual.margin],
            [reference.padding,reference.headGap,reference.gap,reference.margin],ct+" PC05 spacing");
          assert.deepEqual(actual.badge,reference.badge,ct+" Activ role");
          assert.ok(actual.twoCols&&actual.fit,ct+" "+width+" two-column card fits");
          assert.ok(actual.backgrounds.every(v=>v==="none"),ct+" no foreign background");
          assert.deepEqual(actual.header,[status==="active"?active.public_id:archive.public_id,"Панель"]);
          assert.deepEqual(actual.values[0],["Активирована","01.12.2026, 01:02:03 UTC"]);
          assert.deepEqual(actual.values[1],["Деактивация",status==="active"?"01.06.2027, 07:08:09 UTC":"15.12.2026, 04:05:06 UTC"]);
          assert.deepEqual(actual.values[2],["Сгенерировано kWh","123.45678901"]);
          if(status==="active"){
            assert.match(actual.values[3][1],/^\d+д \d+ч \d+м \d+с$/);
            assert.equal(actual.live,"client-stopwatch");
          }else{
            assert.equal(actual.values[3][1],"Срок панели завершён");
            assert.equal(actual.live,null);
          }
          assert.equal(actual.controls,0,"No manual panel lifecycle controls");
          verified++;
        }
      }
    }finally{await users.close();await admins.close();}
  }
  assert.equal(verified,40);
  console.log("ADMIN_PANEL_PC05_PARITY_PASS cases=40 themes=10 no_write=true");
}
