import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

// Local static build only. No live credentials, external request, or write.
export async function verifyAdminPanelCardParity({browser, base, settingsKey, ownerCacheKey, authSessionKey, storageOnly = false}) {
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
  const storageTs="2026-12-30T00:00:00Z";
  const storageVolume=(source,occupied,available)=>({source,observed_at:storageTs,
    total_bytes:String(occupied+available),occupied_bytes:String(occupied),
    available_bytes:String(available),reserved_bytes:"0"});
  const storageGrowth=(hours,delta)=>({delta_bytes:String(delta),
    from_observed_at:new Date(Date.parse(storageTs)-hours*3600000).toISOString(),
    to_observed_at:storageTs,elapsed_seconds:hours*3600});
  const storageFixture=mode=>{
    const unknown={observed_at:storageTs,database_storage_relation:"unknown",database_bytes:null,
      application_storage:null,postgresql_storage:null,
      database_capacity_source:null,database_capacity_bytes:null,
      database_usage_basis_points:null,database_level:null,growth_24h:null,growth_7d:null,growth_30d:null,
      average_daily_growth_bytes:null,forecast_to_80_days:null,forecast_to_90_days:null};
    if(mode==="empty")return unknown;
    const app=storageVolume("application_filesystem",95_000_000_000,5_000_000_000);
    if(mode==="external")return {...unknown,database_bytes:"203022336",application_storage:app};
    if(mode==="test" || mode==="test-full"){
      const size=mode==="test-full"?51_000_000_000:40_000_000_000;
      const capacity=Math.max(50_000_000_000,size);
      return {...unknown,database_bytes:String(size),application_storage:app,
        database_capacity_source:"test_fixture",database_capacity_bytes:String(capacity),
        database_usage_basis_points:size>=capacity?10000:8000,database_level:size>=capacity?"critical":"warning",
        growth_24h:storageGrowth(24,100_000_000),average_daily_growth_bytes:"100000000",
        forecast_to_80_days:0,forecast_to_90_days:size>=capacity?0:50};
    }
    const capacity=10_000_000_000;
    const bp=mode==="warning"?8000:mode==="critical"?9000:7999;
    const size=capacity*bp/10000,free=capacity-size;
    const daily=100_000_000;
    return {...unknown,database_storage_relation:"local",database_bytes:String(size),
      application_storage:app,postgresql_storage:storageVolume("postgresql_volume",size+4_000_000_000,free),
      database_capacity_source:"postgresql_volume",database_capacity_bytes:String(capacity),database_usage_basis_points:bp,
      database_level:bp>=9000?"critical":bp>=8000?"warning":"normal",
      growth_24h:storageGrowth(24,daily),growth_7d:storageGrowth(168,7*daily),
      growth_30d:storageGrowth(720,30*daily),average_daily_growth_bytes:String(daily),
      forecast_to_80_days:Math.max(0,Math.ceil((capacity*0.8-size)/daily)),
      forecast_to_90_days:Math.max(0,Math.ceil((capacity*0.9-size)/daily))};
  };
  async function fixture(ct, role, proofPath = "/admin/panels", economyCalls = null) {
    const context = await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    const who = role==="admin" ? admin : owner;
    await context.route("**/*",async r=>{
      const req=r.request(), url=new URL(req.url());
      const verb=req.method(), api=url.pathname.replace(/\/$/,"");
      const headers={"access-control-allow-origin":origin,"access-control-allow-credentials":"true",
        "access-control-allow-methods":"GET,HEAD,OPTIONS","access-control-allow-headers":req.headers()["access-control-request-headers"]||"*"};
      if(verb==="OPTIONS")return r.fulfill({status:204,headers});
      if(!["GET","HEAD"].includes(verb)){
        if(economyCalls && /\/api\/admin\//.test(api)) economyCalls.writes.push({verb,api});
        return r.abort();
      }
      if(req.resourceType()==="fetch"||req.resourceType()==="xhr"){
        if(/\/api\/auth\/session$/.test(api))return r.fulfill({status:200,headers,json:{global_id:who,provider:"telegram",roles:role==="admin"?["superadmin"]:[]}});
        if(/\/api\/admin\/access$/.test(api))return r.fulfill(role==="admin"
          ?{status:200,headers,json:{global_id:who,role:"SuperAdmin"}}
          :{status:403,headers,json:{detail:"denied"}});
        if(economyCalls && /\/api\/admin\/reports\/overview$/.test(api)) economyCalls.overview++;
        // ADS analytics: only local synthetic reports and telemetry; writes are aborted above.
        if(economyCalls?.ads && role==="admin" && /\/api\/admin\/ads\/providers$/.test(api)){
          economyCalls.ads.providers++;
          const names=[["adsgram","AdsGram"],["monetag","Monetag"],["adexium","Adexium"],["gigapub","GigaPub"],["cleanads","CleanAds"],["adloop","Adloop"],["adsun","Adsun"]];
          return r.fulfill({status:200,headers,json:names.map(([code,title],priority)=>({
            code,title,priority,enabled:priority<2,is_active:priority<2,miniapp_enabled:true,
            bot_enabled:false,rewarded_enabled:true,is_configured:priority<2,
            health:priority<2?"healthy":"unknown",public_config:{},secret_masks:{},config_schema:[],
            contract_status:"READY",source:"db",
          }))});
        }
        if(economyCalls?.ads && role==="admin" && /\/api\/admin\/ads\/dashboard$/.test(api)){
          const period=url.searchParams.get("period"); economyCalls.ads.dashboard.push(period);
          const empty={days:0,impressions:null,revenue_usd:null,revenue_per_impression_usd:null};
          const known={days:period==="30d"?30:7,impressions:21,revenue_usd:"1.23456789",revenue_per_impression_usd:"0.05878895"};
          const zero={days:1,impressions:0,revenue_usd:"0.00000000",revenue_per_impression_usd:null};
          return r.fulfill({status:200,headers,json:{period,overall:{completed_rewarded_views:12},
            provider_reports:{from_date:"2026-12-24",to_date:"2026-12-30",contributing_providers:2,
              overall:known,providers:[
                {provider:"adsgram",period:known,lifetime:known,supported:true,updated_at:null},
                {provider:"monetag",period:zero,lifetime:zero,supported:true,updated_at:null},
                {provider:"adexium",period:empty,lifetime:empty,supported:true,updated_at:null},
                ...["gigapub","cleanads","adloop","adsun"].map(provider=>({provider,period:empty,lifetime:empty,supported:false,updated_at:null})),
              ]},
            providers:[
              {provider:"adsgram",requests:20,fill_rate:0.75,shows:15,completion_rate:0.8,completions:12,valued_rate:1,clicks:0,no_fill:5,errors:0,fallback_out:0},
              {provider:"monetag",requests:0,fill_rate:0,shows:0,completion_rate:0,completions:0,valued_rate:0,clicks:0,no_fill:0,errors:0,fallback_out:0},
            ],
            geo:[{country:"UA",successful_views:12,best_provider:"adsgram"}],
            languages:[{language:"uk",successful_views:12}],
            tasks:[{task:"ad_view",primary_provider:"adsgram",actual_provider:"adsgram",completions:12}],timeline:[],
          }});
        }
        if(economyCalls?.ads && role==="admin" && /\/api\/admin\/ads\/revenue-optimizer$/.test(api)){
          economyCalls.ads.optimizer++;
          return r.fulfill({status:200,headers,json:{metric:"observed_revenue_per_request",min_requests:20,
            recommended_order:["adsgram"],ranked:[],insufficient_data:[],auto_apply_enabled:false}});
        }
        if(economyCalls?.storage && role==="admin" && /\/api\/admin\/observability\/storage$/.test(api)){
          economyCalls.storage.reads++;
          return economyCalls.storage.mode==="unavailable"
            ? r.fulfill({status:503,headers,json:{detail:"synthetic unavailable"}})
            : r.fulfill({status:200,headers,json:storageFixture(economyCalls.storage.mode)});
        }
        if(economyCalls && role==="admin" && /\/api\/admin\/reports\/economy$/.test(api)){
          const period=url.searchParams.get("period"); economyCalls.periods.push(period);
          if(economyCalls.initialPending) { await economyCalls.initialPending; economyCalls.initialPending=null; }
          const amount="900719925474099299.12345678";
          const income=[{currency:"GRAM",paid:"0.000000001",legacy_gram_paid_d8:"1.00000001"},
            {currency:"USDT",paid:"1.234567",legacy_gram_paid_d8:null},
            {currency:"EFHC",paid:amount,legacy_gram_paid_d8:null}];
          return r.fulfill({status:200,headers,json:{period,as_of:"2026-12-30T00:20:00Z",
            period_start:period==="all"?null:period==="24h"?"2026-12-29T00:20:00Z":period==="7d"?"2026-12-23T00:20:00Z":"2026-11-30T00:20:00Z",
            history_scope:"retained_verified",receipts:income.map((row,i)=>({...row,efhc_received:i===0?amount:"0.00000000"})),
            receipts_total_efhc_received:amount,vip_income:income.map((row,i)=>i===1?{...row,paid:null}:row),
            withdrawals:{paid_efhc:"0.00000000",pending_held_efhc:amount},
            generation:{credited_efhc:amount,generated_kwh_total:null,pending_kwh:"0.00000000"},
            bonuses:{awarded_efhcb:amount,outstanding_efhcb:null},snapshot:{as_of:"2026-12-30T00:20:00Z",
              bank_reserve_efhc:"-0.00000001",users_main_efhc:amount,users_bonus_efhc:null,circulation_efhc:amount,
              actual_mass_efhc:amount,panel_spent_efhc:amount,converted_kwh:"0.00000000",
              new_obligations_efhcm:"-1.00000001",fixed_obligations_efhcm:"2.00000000",integrity_delta_efhc:"0.00000000"},
            bank_statement:{opening_efhc:"10.00000000",credit_efhc:"4.00000000",debit_efhc:"3.00000000",closing_efhc:"11.00000000"}}});
        }
        if(economyCalls && role==="admin" && /\/api\/admin\/reports\/retention-preview$/.test(api)){
          economyCalls.retention++;
          const ts="2026-12-30T00:00:00Z";
          const names=["efhc_transfers_log","payment_intents","shop_orders","withdraw_requests","withdraw_outcome_events","ton_inbox_logs"];
          return r.fulfill({status:200,headers,json:{
            observed_at:ts,cutoff_at:"2025-12-25T00:00:00Z",minimum_age_days:370,
            age_count_limit:100000,cleanup_available:false,safe_eligible_count:"0",safe_eligible_bytes:"0",
            reason:"archival_contract_required",
            storage:storageFixture("external"),
            tables:names.map((name,i)=>({name,heap_bytes:"100",table_bytes:"110",
              indexes_bytes:"10",toast_bytes:"5",total_bytes:"120",
              age_candidate_count:i===0?null:"0",age_count_state:i===0?"unavailable":"exact"})),
          }});
        }
        if(economyCalls && role==="admin" && /\/api\/admin\/reports\/economy\/monthly$/.test(api)){
          economyCalls.months++;
          // Strict selected-period contract: dated stocks, absent values
          // and independent Bank statement, never the live all-history data.
          const values={gram_paid:null,gram_legacy_paid:null,usdt_paid:null,efhc_paid:null,
            gram_received:null,usdt_received:null,efhc_received:null,receipts_total:null,
            vip_gram_paid:null,vip_gram_legacy_paid:null,vip_usdt_paid:null,vip_efhc_paid:null,
            withdrawals_paid:null,generation_credited:null,bonus_awarded:null,
            stock_reserve:null,stock_users_main:null,stock_users_bonus:null,stock_circulation:null,
            stock_generated_kwh:null,stock_pending_kwh:null,stock_pending_held:null,
            stock_actual_mass:null,stock_panel_spent:null,stock_converted_kwh:null,
            stock_new_obligations:null,stock_fixed_obligations:null,stock_integrity_delta:null,
            bank_opening:null,bank_credit:null,bank_debit:null,bank_closing:null};
          assert.equal(url.searchParams.get("year"),"2026");
          const month=(month_start,period_end,generation,bank)=>({month_start,period_end,
            computed_at:period_end+"T00:05:00Z",coverage:"expired_possible",state:"closed",
            stock_as_of:period_end+"T00:00:01Z",pending_as_of:null,
            values:{...values,gram_paid:"0.000000001",generation_credited:generation,
              vip_usdt_paid:"1.234567",stock_reserve:bank.bank_closing,...bank}});
          const periods=[month("2026-10-01","2026-11-01","2.00000000",{
              bank_opening:"11.00000000",bank_credit:"12.00000000",bank_debit:"3.00000000",bank_closing:"20.00000000"}),
            month("2026-11-01","2026-12-01","900719925474099299.12345678",{
              bank_opening:"20.00000000",bank_credit:"7.00000000",bank_debit:"5.00000000",bank_closing:"22.00000000"})];
          const latest=periods[1];
          return r.fulfill({status:200,headers,json:{months:[],next_before:null,year_report:{
            year:2026,period_start:"2026-01-01",period_end:"2026-12-30",expected_months:12,
            periods,missing_months:["2026-01-01","2026-02-01","2026-03-01","2026-04-01","2026-05-01","2026-06-01","2026-07-01","2026-08-01","2026-09-01","2026-12-01"],coverage:"expired_possible",
            stock_as_of:latest.stock_as_of,pending_as_of:latest.pending_as_of,
            values:{...values,stock_reserve:latest.values.stock_reserve,
              gram_paid:"0.000000002",vip_usdt_paid:"2.469134",generation_credited:"900719925474099301.12345678",
              bank_credit:"19.00000000",bank_debit:"8.00000000"},
            partial_fields:Object.keys(values).filter(key=>!key.startsWith("stock_")&&key!=="bank_opening"&&key!=="bank_closing"),
          }}});
        }
        if(role==="admin"&&/\/api\/admin\/panels$/.test(api))return r.fulfill({status:200,headers,json:{ok:true,items:[active,archive],next_cursor:null}});
        if(role==="user"&&/\/api\/panels\/active$/.test(api))return r.fulfill({status:200,headers,json:pageData(active)});
        if(role==="user"&&/\/api\/panels\/archive$/.test(api))return r.fulfill({status:200,headers,json:pageData(archive)});
      }
      return url.origin===origin ? r.continue() : r.abort();
    });
    await context.addInitScript(({role,ct,who,owner,settingsKey,ownerCacheKey,authSessionKey,snapshot,activeData,archiveData,now,proofPath})=>{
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
        window.__EFHC_ADMIN_PROOF_PATH__=proofPath;
      }
    },{role,ct,who,owner,settingsKey,ownerCacheKey,authSessionKey,snapshot,activeData:pageData(active),archiveData:pageData(archive),now,proofPath});
    return context;
  }
  if (storageOnly) { await verifyStorage(); return; }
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
  // Same loaded styles, state and content; only swap semantic classes for
  // their transitional names to prove equal computed cascade and geometry.
  const identityCss=["globals.css","admin-theme03-canon.css"].map(name=>
    readFileSync(new URL("../../../frontend/src/styles/"+name,import.meta.url),"utf8")).join("\n");
  const identityPairs=new Map();
  for(const [,legacy,semantic] of identityCss.matchAll(/:is\(\.([\w-]+),\.([\w-]+)\)/g)){
    if(legacy.replace(/-v\d+/g,"")===semantic&&/^(?:efhc-admin-|admin-home-bank-charts)/.test(semantic))identityPairs.set(semantic,legacy);
  }
  assert.equal(identityPairs.size,35);
  const markerNames=["data-admin-search-geometry","data-admin-panels-log-export","data-admin-reports-global-id-scope"];
  const verifyIdentityMaterial=async page=>{
    const result=await page.evaluate(({pairs,markerNames})=>{
      const aliases=new Map(pairs);
      const targets=[...document.querySelectorAll("[class]")].filter(node=>[...node.classList].some(name=>aliases.has(name)));
      const markers=markerNames.flatMap(name=>[...document.querySelectorAll("["+name+"]")].map(node=>[node,name,node.getAttribute(name)]));
      const related=[...new Set([...targets,...markers.map(([node])=>node)].flatMap(node=>[node,...node.querySelectorAll("*")]))];
      const props=["display","position","gridTemplateColumns","flexDirection","gap","padding","margin","fontSize","fontWeight","color","backgroundColor","backgroundImage","borderTopWidth","borderTopColor","borderRadius","boxShadow"];
      const read=()=>related.map(node=>{
        const style=getComputedStyle(node),rect=node.getBoundingClientRect();
        return [...props.map(key=>style[key]),...["x","y","width","height"].map(key=>Math.round(rect[key]*100)/100)];
      });
      const snapshots=targets.map(node=>[node,node.getAttribute("class")]);
      const before=read();
      const difference=after=>before.findIndex((row,index)=>row.some((value,column)=>value!==after[index]?.[column]));
      let aliasDifference,markerDifference;
      try{
        for(const node of targets)for(const name of [...node.classList])if(aliases.has(name)){
          node.classList.remove(name);node.classList.add(aliases.get(name));
        }
        aliasDifference=difference(read());
      }finally{for(const [node,original] of snapshots)node.setAttribute("class",original);}
      try{
        for(const [node,name] of markers)node.setAttribute(name,"efhc-neutral-marker-probe");
        markerDifference=difference(read());
      }finally{for(const [node,name,original] of markers)node.setAttribute(name,original);}
      return {count:targets.length,markerCount:markers.length,aliasDifference,markerDifference};
    },{pairs:[...identityPairs],markerNames});
    assert.ok(result.count>0,"semantic Admin DOM is absent");
    assert.ok(result.markerCount>0,"semantic Admin marker DOM is absent");
    assert.equal(result.aliasDifference,-1,"legacy-only identity changed computed material or geometry");
    assert.equal(result.markerDifference,-1,"neutral marker changed computed material or geometry");
  };
  let identityVerified=0;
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
          const [label,value]=n.children;
          const row=n.getBoundingClientRect(), l=label.getBoundingClientRect(), v=value.getBoundingClientRect();
          const css=getComputedStyle(n);
          return {text:n.textContent,alignment:css.justifyContent,border:css.borderTopWidth,
            left:Math.abs(l.left-row.left)<=1,oneLine:Math.abs(l.top-v.top)<=2,
            adjacent:v.left-l.right>=0&&v.left-l.right<=parseFloat(css.columnGap)+1};
        });
        const {alignment,...countGeometry}=count;
        // Keep the physical start/adjacency checks independent of browser CSS serialization.
        assert.ok(["flex-start","flow-start"].includes(alignment),ct+` count alignment ${alignment}`);
        assert.deepEqual(countGeometry,{text:"Найдено: 2",border:"0px",left:true,oneLine:true,adjacent:true});
        await verifyIdentityMaterial(a);
        identityVerified++;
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

  // The same protected Admin fixture covers the new read-only economic page.
  // Synthetic responses include D9, D6, huge D8, true zero, absent data, and
  // a signed Bank snapshot. No live API request, polling, wallet or mutation.
  let releaseInitial;
  const initialPending=new Promise(resolve=>{releaseInitial=resolve;});
  const calls={periods:[],months:0,overview:0,writes:[],initialPending};
  const economy=await fixture("CT-03","admin","/admin/economy",calls);
  try {
    const page=await economy.newPage();
    await page.goto(base+"admin/economy/",{waitUntil:"domcontentloaded",timeout:25000});
    const screen=page.locator('[data-admin-economy="true"]');
    const flow=screen.locator('[data-admin-economy-flow="true"]');
    const current=screen.locator('[data-admin-economy-current="true"]');
    const ring=screen.locator(".efhc-loading-indicator-ring");
    await ring.waitFor({state:"visible",timeout:25000});
    // Real pending Admin GET: functional indicator rotates in normal, app,
    // and device motion-reduction modes; no other animation is exempt.
    for(const [device,app] of [["no-preference",false],["no-preference",true],["reduce",false],["reduce",true]]){
      await page.emulateMedia({reducedMotion:device});
      await page.evaluate(value=>{if(value)document.documentElement.dataset.reduceMotion="1";else delete document.documentElement.dataset.reduceMotion;},app);
      const animation=await ring.evaluate(async el=>{
        const before=getComputedStyle(el).transform;
        await new Promise(resolve=>setTimeout(resolve,120));
        const style=getComputedStyle(el);
        return {before,after:style.transform,name:style.animationName,state:style.animationPlayState};
      });
      assert.notEqual(animation.name,"none",`functional ring animation ${device}/${app}`);
      assert.equal(animation.state,"running");
      assert.notEqual(animation.before,animation.after,`functional ring physically rotates ${device}/${app}`);
    }
    await page.emulateMedia({reducedMotion:"no-preference"});
    await page.evaluate(()=>delete document.documentElement.dataset.reduceMotion);
    releaseInitial();
    await flow.waitFor({state:"visible",timeout:25000});
    await ring.waitFor({state:"hidden"});
    await current.waitFor({state:"visible"});
    const monthly=screen.locator('[data-admin-economy-monthly="true"]');
    assert.equal(calls.months,0,"all-history view does not mix in a monthly slice");
    assert.equal(await monthly.count(),0);
    assert.deepEqual(calls.periods,["all"],"single first economy GET");
    assert.equal(calls.overview,0,"no redundant overview");
    const monthPicker=screen.getByRole("button",{name:"Период отчёта",exact:true});
    assert.equal(await screen.locator("select").count(),0,"no native period selector");
    assert.match(await monthPicker.innerText(),/Весь период/);
    const currentText=await current.textContent();
    assert.match(currentText,/−<0\.01 EFHC/);
    assert.match(currentText,/0 kWh/);
    assert.match(currentText,/Новые обязательства/);
    assert.match(currentText,/Зафиксированные обязательства/);
    const statement=screen.locator('[data-admin-economy-statement="true"]');
    assert.match(await statement.innerText(),/Кредит\s*4 EFHC/);
    assert.match(await statement.innerText(),/Дебет\s*3 EFHC/);
    assert.ok(await current.locator('[aria-label="Нет подтверждённых данных"]').count()>0);
    const text=await flow.innerText();
    assert.match(text,/900719925474099299 EFHC/);
    assert.match(text,/<0\.01 GRAM/);
    assert.match(text,/1 USDT/);
    assert.match(text,/1 GRAM/);
    assert.match(text,/0 EFHC/);
    assert.ok(await flow.locator('[title="900719925474099299.12345678 EFHC"]').count()>0);
    assert.ok(await flow.locator('[title="0.000000001 GRAM"]').count()>0);
    async function checkEconomyGeometry(width, tableCount) {
      await page.setViewportSize({width,height:844});
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      const fit=await screen.evaluate(node=>{
        const base=node.getBoundingClientRect(), rect=el=>el.getBoundingClientRect();
        const elements=[...node.querySelectorAll("table,th,td")].filter(el=>el.getClientRects().length);
        const cells=[...node.querySelectorAll("th,td")].filter(el=>el.getClientRects().length);
        return {screen:base.left>=-1&&base.right<=innerWidth+1&&node.scrollWidth<=node.clientWidth+1,
          all:elements.every(el=>rect(el).left>=base.left-1&&rect(el).right<=base.right+1&&el.scrollWidth<=el.clientWidth+1),
          text:cells.every(el=>{const range=document.createRange();range.selectNodeContents(el);
            const r=rect(el);return [...range.getClientRects()].every(x=>x.left>=r.left-1&&x.right<=r.right+1);}),
          tables:node.querySelectorAll("table").length};
      });
      assert.ok(fit.screen&&fit.all&&fit.text,JSON.stringify({width,fit}));
      assert.equal(fit.tables,tableCount);
    }
    for (const width of [320,390,1280]) await checkEconomyGeometry(width,6);
    async function openYear() {
      await monthPicker.click();
      const picker=page.locator('[data-admin-economy-period-picker="true"]');
      await picker.waitFor({state:"visible"});
      assert.equal(await monthPicker.getAttribute("aria-expanded"),"true");
      assert.equal(await picker.locator('[data-admin-economy-year-grid] button').count(),4);
      assert.ok(await picker.getByRole("button",{name:"2027",exact:true}).isDisabled());
      await picker.getByRole("button",{name:"2026",exact:true}).click();
      assert.equal(await page.getByRole("dialog").count(),1);
      assert.equal(await picker.locator('[data-admin-economy-month-grid] button').count(),12);
      return picker;
    }
    let picker=await openYear();
    await picker.getByRole("button",{name:/ноябрь 2026/}).click();
    await monthly.locator("table").first().waitFor({state:"visible"});
    assert.equal(calls.months,1);
    assert.match(await monthly.innerText(),/900719925474099299 EFHCm/);
    assert.equal(await monthly.locator("details").getAttribute("open"),null);
    await monthly.getByText("Полный месячный срез",{exact:true}).click();
    assert.match(await monthly.innerText(),/Часть исторических подтверждений/);
    await monthly.getByText("Полный месячный срез",{exact:true}).click();
    assert.ok(await monthly.locator('[aria-label="Нет подтверждённых данных"]').count()>0);
    assert.doesNotMatch(await current.textContent(),/−<0\.01 EFHC/,"no live stocks leak into closed month");
    assert.doesNotMatch(await statement.innerText(),/Кредит\s*4 EFHC/,"no live statement leaks into month");
    assert.match(await current.innerText(),/22 EFHC/,"selected month shows its dated stock");
    assert.match(await current.innerText(),/Снимок Банка/);
    assert.equal(await current.locator('time[datetime="2026-12-01T00:00:01Z"]').count(),1);
    assert.match(await statement.innerText(),/Кредит\s*7 EFHC/);
    assert.match(await statement.innerText(),/Дебет\s*5 EFHC/);
    // Canon role A/B: real monthly Economy DOM, all CT and pre-restoration
    // default, comparing rendered pixels rather than color serialization.
    const palette=JSON.parse(readFileSync(new URL("../../../frontend/src/design-system/color-theme-registry.json",import.meta.url),"utf8")).themes;
    const outlines=await screen.evaluate((node,themes)=>{
      const root=document.documentElement, attr=root.getAttribute("data-admin-active-color-theme-id");
      const prior=root.style.getPropertyValue("--efhc-admin-palette-accent"), priority=root.style.getPropertyPriority("--efhc-admin-palette-accent");
      const targets=[node.querySelector("table"),node.querySelector('[aria-label="Банковское состояние"] > div'),node.querySelector('[data-admin-economy-monthly] > details') || node.querySelector('[data-admin-economy-monthly] details')];
      if(targets.some(el=>!el)) throw Error("Economy three canonical outline roles must exist");
      const ctx=document.createElement("canvas").getContext("2d",{willReadFrequently:true});
      const pixel=color=>{
        ctx.clearRect(0,0,1,1);ctx.fillStyle=color;ctx.fillRect(0,0,1,1);
        return [...ctx.getImageData(0,0,1,1).data];
      };
      const capture=el=>{const s=getComputedStyle(el);return ["Top","Right","Bottom","Left"].map(side=>[s["border"+side+"Width"],s["border"+side+"Style"],pixel(s["border"+side+"Color"])]);};
      const result=[];
      try {
        for(const theme of [null,...themes]){
          if(theme){root.setAttribute("data-admin-active-color-theme-id",theme.id);root.style.setProperty("--efhc-admin-palette-accent",theme.accent);}
          else {root.removeAttribute("data-admin-active-color-theme-id");root.style.removeProperty("--efhc-admin-palette-accent");}
          for(const [index,el] of targets.entries()){
            const original=el.getAttribute("style");
            try {
              const actual=capture(el);
              el.style.border="1px solid color-mix(in srgb,var(--efhc-admin-canon-accent) 24%,transparent)";
              const before=capture(el);
              el.style.border="1px solid var(--efhc-admin-canon-border)";
              const after=capture(el);
              result.push({theme:theme?.id??"default",role:index,actual,before,after});
            }finally{if(original===null)el.removeAttribute("style");else el.setAttribute("style",original);}
          }
        }
      }finally{
        if(attr===null)root.removeAttribute("data-admin-active-color-theme-id");else root.setAttribute("data-admin-active-color-theme-id",attr);
        if(prior)root.style.setProperty("--efhc-admin-palette-accent",prior,priority);else root.style.removeProperty("--efhc-admin-palette-accent");
      }
      return result;
    },palette);
    assert.equal(outlines.length,33);
    for(const row of outlines){
      assert.deepEqual(row.before,row.after,JSON.stringify(row));
      assert.deepEqual(row.actual,row.after,JSON.stringify(row));
      if(row.theme!=="default")assert.ok(row.actual.every(side=>side[0]==="1px"&&side[1]==="solid"&&side[2][3]>0),JSON.stringify(row));
    }
    console.log("ADMIN_ECONOMY_CANON_OUTLINE_AB_PASS cases="+outlines.length);
    for (const width of [320,390,1280]) {
      await checkEconomyGeometry(width,8);
      picker=await openYear();
      const squares=await picker.locator('[data-admin-economy-month-grid] button').evaluateAll(nodes=>nodes.map(el=>{
        const box=el.getBoundingClientRect(), style=getComputedStyle(el);
        return {w:box.width,h:box.height,border:style.borderColor};
      }));
      assert.equal(squares.length,12);
      assert.ok(squares.every(rect=>Math.abs(rect.w-rect.h)<=1&&Math.abs(rect.w-squares[0].w)<=1&&rect.border===squares[0].border),JSON.stringify({width,squares}));
      await picker.getByRole("button",{name:/К годам/}).click();
      const years=await picker.locator('[data-admin-economy-year-grid] button').evaluateAll(nodes=>nodes.map(el=>el.getBoundingClientRect().toJSON()));
      assert.ok(years.every(rect=>Math.abs(rect.width-rect.height)<=1&&Math.abs(rect.width-years[0].width)<=1));
      await page.keyboard.press("Escape");
      await picker.waitFor({state:"hidden"});
    }
    picker=await openYear();
    await picker.getByRole("button",{name:/октябрь 2026/}).click();
    assert.match(await monthPicker.innerText(),/октябрь 2026/);
    await monthly.getByText("2 EFHCm",{exact:true}).first().waitFor();
    assert.equal(calls.months,1,"same-year month selection uses one shared projection");
    picker=await openYear();
    await picker.getByRole("button",{name:"Весь год",exact:true}).click();
    assert.match(await monthPicker.innerText(),/2026/);
    await monthly.getByText("Полный годовой срез",{exact:true}).waitFor();
    assert.match(await monthly.innerText(),/900719925474099301 EFHCm/);
    assert.match(await flow.innerText(),/Доступно периодов: 2\/12/);
    assert.match(await current.innerText(),/22 EFHC/,"annual stock is the latest actual sample");
    assert.match(await statement.innerText(),/Кредит\s*19 EFHC/);
    assert.match(await statement.innerText(),/Дебет\s*8 EFHC/);
    assert.deepEqual(calls.periods,["all"]);
    assert.equal(calls.months,1,"annual selection does not duplicate same-year read");
    // The currently visible annual flow can survive until React dispatches
    // the refresh. Wait for the actual two GET responses, not old DOM.
    const overviewRefresh=page.waitForResponse(response=>{
      const url=new URL(response.url());
      return response.request().method()==="GET" && response.ok() &&
        /\/api\/admin\/reports\/economy\/?$/.test(url.pathname) && url.searchParams.get("period")==="all";
    });
    const yearRefresh=page.waitForResponse(response=>{
      const url=new URL(response.url());
      return response.request().method()==="GET" && response.ok() &&
        /\/api\/admin\/reports\/economy\/monthly\/?$/.test(url.pathname) && url.searchParams.get("year")==="2026";
    });
    await page.locator('[data-admin-page-refresh="true"]').click();
    await Promise.all([overviewRefresh,yearRefresh]);
    await flow.waitFor({state:"visible"});
    assert.deepEqual(calls.periods,["all","all"]);
    await monthly.locator("table").first().waitFor({state:"visible"});
    assert.equal(calls.months,2);
    assert.equal(calls.overview,0);
    assert.deepEqual(calls.writes,[]);
    console.log("ADMIN_ECONOMY_READONLY_PARITY_PASS widths=320,390,1280 no_write=true");
  } finally { releaseInitial(); await economy.close(); }

  // Compact analytics: actual native 320/390 layout, no synthetic financial writes.
  const adsCalls={ads:{providers:0,dashboard:[],optimizer:0},overview:0,writes:[]};
  const adsContext=await fixture("CT-03","admin","/admin/ads",adsCalls);
  try {
    const page=await adsContext.newPage();
    await page.goto(base+"admin/ads/",{waitUntil:"domcontentloaded",timeout:25000});
    const surface=page.locator('[data-admin-ads-surface="tasks-simple"]');
    await surface.locator('[data-admin-ads-map]').waitFor({state:"visible",timeout:25000});
    await surface.locator('[data-admin-ads-provider-cards], .efhc-admin-ads-provider-cards').waitFor({state:"visible"});
    const details=surface.locator('[data-admin-ads-analytics]');
    assert.equal(await details.getAttribute("open"),null);
    assert.equal(adsCalls.ads.optimizer,0);
    await details.locator(":scope > summary").click();
    const analytics=details.locator('[data-admin-ads-compact-analytics]');
    const optimization=analytics.locator('[data-admin-ads-optimizer]');
    await optimization.getByText("Есть рекомендация",{exact:true}).waitFor();
    assert.equal(adsCalls.ads.optimizer,1);
    assert.deepEqual(adsCalls.ads.dashboard,["7d"]);
    await analytics.locator('[data-admin-ads-performance-provider="adsgram"]').waitFor({state:"visible"});
    assert.equal(await analytics.locator('[data-admin-ads-performance-provider]').count(),7);
    const known=analytics.locator('[data-admin-ads-performance-provider="adsgram"]');
    assert.match(await known.innerText(),/21/);
    assert.match(await known.innerText(),/\$1\.23456789/);
    assert.match(await known.innerText(),/Завершено · EFHC/);
    const zero=analytics.locator('[data-admin-ads-performance-provider="monetag"]');
    assert.match(await zero.innerText(),/\$0\.00000000/);
    assert.doesNotMatch(await zero.innerText(),/Доход за показ/);
    const absent=analytics.locator('[data-admin-ads-performance-provider="adexium"]');
    assert.match(await absent.innerText(),/Нет отчёта/);
    assert.doesNotMatch(await absent.innerText(),/\$0/);
    const telemetry=analytics.locator('[data-admin-ads-detail="telemetry"]');
    const audience=analytics.locator('[data-admin-ads-detail="audience"]');
    assert.equal(await telemetry.getAttribute("open"),null);
    assert.equal(await audience.getAttribute("open"),null);
    await telemetry.locator(":scope > summary").click();
    await audience.locator(":scope > summary").click();
    assert.match(await telemetry.locator('[data-admin-ads-telemetry-provider="monetag"]').innerText(),/—/);
    assert.match(await audience.innerText(),/UA/);
    for(const width of [320,390]){
      await page.setViewportSize({width,height:844});
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      const fit=await analytics.evaluate(node=>{
        const box=node.getBoundingClientRect();
        const visible=[...node.querySelectorAll("section,details,dl,dt,dd,button")].filter(el=>el.getClientRects().length>0);
        return box.left>=-1&&box.right<=innerWidth+1&&node.scrollWidth<=node.clientWidth+1&&
          visible.every(el=>{const r=el.getBoundingClientRect();return r.left>=box.left-1&&r.right<=box.right+1&&el.scrollWidth<=el.clientWidth+1});
      });
      assert.ok(fit,`ads analytics exceeds ${width}px`);
    }
    assert.equal(adsCalls.ads.optimizer,1,"local detail expand does not read optimizer");
    assert.deepEqual(adsCalls.ads.dashboard,["7d"]);
    await details.locator(":scope > summary").click();
    await details.locator(":scope > summary").click();
    await optimization.getByText("Есть рекомендация",{exact:true}).waitFor();
    assert.equal(adsCalls.ads.optimizer,1,"reopen reuses recommendation");
    await analytics.getByRole("button",{name:"30 дней",exact:true}).click();
    await known.getByText("30 дн.",{exact:true}).waitFor();
    assert.deepEqual(adsCalls.ads.dashboard,["7d","30d"]);
    assert.equal(adsCalls.ads.optimizer,1);
    await analytics.getByRole("button",{name:"Свой период",exact:true}).click();
    assert.equal(await analytics.locator('select,input[type="date"]').count(),0);
    assert.ok(await analytics.getByRole("button",{name:"Применить период",exact:true}).isDisabled());
    assert.deepEqual(adsCalls.ads.dashboard,["7d","30d"],"custom draft does not relabel or fetch");
    assert.deepEqual(adsCalls.writes,[]);
    console.log("ADMIN_ADS_COMPACT_ANALYTICS_PASS widths=320,390 no_write=true");
  } finally { await adsContext.close(); }

  // Scoped emergency inventory only on deliberate opening.
  const retentionCalls={retention:0,overview:0,writes:[]};
  const reports=await fixture("CT-03","admin","/admin/reports",retentionCalls);
  try {
    const page=await reports.newPage();
    await page.goto(base+"admin/reports/",{waitUntil:"domcontentloaded",timeout:25000});
    const open=page.getByRole("button",{name:"Аварийная очистка",exact:true});
    await open.waitFor({state:"visible",timeout:25000});
    assert.equal(retentionCalls.retention,0);
    await open.click();
    const preview=page.locator("[data-admin-retention-preview]");
    await preview.getByText("Разрешено очистить",{exact:true}).waitFor();
    assert.match(await preview.innerText(),/Не подсчитано/);
    assert.match(await preview.innerText(),/Заполненность ёмкости базы/);
    assert.match(await preview.innerText(),/Свободно на диске приложения/);
    assert.match(await preview.innerText(),/Заполненность ёмкости базы\s+Недоступно/);
    assert.match(await preview.innerText(),/Разрешено очистить\s+0/);
    assert.equal(retentionCalls.retention,1);
    for(const width of [320,390,1280]){
      await page.setViewportSize({width,height:844});
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      assert.ok(await preview.evaluate(node=>node.scrollWidth<=node.clientWidth+1));
      await verifyIdentityMaterial(page);
      identityVerified++;
    }
    assert.equal(await preview.getByRole("button").count(),0,"no purge controls");
    await page.getByRole("button",{name:"Закрыть",exact:true}).last().click();
    assert.equal(await preview.count(),0);
    assert.deepEqual(retentionCalls.writes,[]);
    console.log("ADMIN_RETENTION_READONLY_PREVIEW_PASS widths=320,390,1280 no_write=true");
    assert.equal(identityVerified,23);
    console.log("ADMIN_SEMANTIC_IDENTITY_MATERIAL_PASS cases=23 themes=10 no_write=true");
    console.log("ADMIN_SEMANTIC_MARKER_MATERIAL_PASS cases=23 themes=10 no_write=true");
  } finally { await reports.close(); }

  // OWNER storage display acceptance uses only dedicated synthetic reads in
  // this local, browser-scoped fixture. No fake measurements reach TEST DB.
  async function verifyStorage(){
  const storageCalls={overview:0,writes:[],storage:{mode:"normal",reads:0}};
  const system=await fixture("CT-03","admin","/admin/system",storageCalls);
  try {
    const page=await system.newPage();
    await page.goto(base+"admin/system/",{waitUntil:"domcontentloaded",timeout:25000});
    const screen=page.locator('[data-admin-storage-status="true"]');
    const progress=screen.getByRole("progressbar",{name:"Заполненность ёмкости базы"});
    const waitLevel=async (bp,level)=>{
      await screen.locator('[data-storage-level="'+level+'"]').waitFor({state:"visible",timeout:25000});
      assert.equal(await progress.getAttribute("aria-valuenow"),String(bp/100));
    };
    const refresh=async mode=>{
      const before=storageCalls.storage.reads;
      storageCalls.storage.mode=mode;
      const response=page.waitForResponse(r=>/\/api\/admin\/observability\/storage\/?$/.test(new URL(r.url()).pathname));
      await page.locator('[data-admin-page-refresh="true"]').click();
      await response;
      assert.equal(storageCalls.storage.reads,before+1,"one storage GET per explicit refresh");
    };
    await waitLevel(7999,"normal");
    assert.equal(storageCalls.storage.reads,1,"single entry storage GET");
    assert.match(await screen.innerText(),/До 80%\s+≈ 1 дн\./);
    assert.match(await screen.innerText(),/До 90%\s+≈ 11 дн\./);
    assert.match(await screen.innerText(),/Среднесуточный рост\s+\+95\.3 MiB/);
    for(const width of [320,390,1280]){
      await page.setViewportSize({width,height:844});
      await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
      assert.ok(await screen.evaluate(node=>{
        const rect=node.getBoundingClientRect();
        return rect.left>=-1&&rect.right<=innerWidth+1&&node.scrollWidth<=node.clientWidth+1;
      }),"storage layout overflow at "+width+"px");
      assert.equal(await progress.getAttribute("aria-valuenow"),"79.99");
      // Match the actual delivered Database row, not the unbundled source
      // stylesheet. The disclosure keeps the same four corners in both states.
      const disclosure=page.locator("details.efhc-admin-system-technical-details:not([data-admin-task-manager])");
      const summary=disclosure.locator("summary");
      const database=page.locator(".efhc-admin-system-health-row")
        .filter({has:page.getByText("База данных",{exact:true})});
      const geometry=el=>el.evaluate(node=>{
        const style=getComputedStyle(node),rect=node.getBoundingClientRect();
        return {radius:[style.borderTopLeftRadius,style.borderTopRightRadius,
            style.borderBottomRightRadius,style.borderBottomLeftRadius],
          width:rect.width,height:rect.height,left:rect.left,right:rect.right,
          fits:rect.left>=-1&&rect.right<=innerWidth+1&&node.scrollWidth<=node.clientWidth+1};
      });
      await disclosure.waitFor({state:"visible"});
      await database.waitFor({state:"visible"});
      assert.equal(await disclosure.evaluate(node=>node.open),false);
      const donor=await geometry(database),closed=await geometry(disclosure);
      assert.ok(donor.radius.every(value=>parseFloat(value)>0),"Database donor has rounded corners");
      assert.deepEqual(closed.radius,donor.radius,width+"px closed technical disclosure radius");
      await summary.click();
      await disclosure.locator("[data-admin-runtime-posture]").waitFor({state:"visible"});
      assert.equal(await disclosure.evaluate(node=>node.open),true);
      const opened=await geometry(disclosure);
      assert.deepEqual(opened.radius,donor.radius,width+"px expanded technical disclosure radius");
      assert.ok(opened.fits&&closed.fits&&opened.height>closed.height,
        JSON.stringify({width,closed,opened}));
      assert.ok(Math.abs(opened.width-closed.width)<=1&&Math.abs(opened.left-closed.left)<=1,
        "expansion must not deform frame width or alignment");
      await summary.click();
      await disclosure.locator("[data-admin-runtime-posture]").waitFor({state:"hidden"});
      assert.equal(await disclosure.evaluate(node=>node.open),false);
      const reclosed=await geometry(disclosure);
      assert.deepEqual(reclosed.radius,donor.radius,width+"px reclosed disclosure radius");
      assert.ok(Math.abs(reclosed.width-closed.width)<=1&&Math.abs(reclosed.height-closed.height)<=1,
        "collapse restores original frame geometry");
    }
    await refresh("warning");
    await waitLevel(8000,"warning");
    assert.match(await screen.innerText(),/До 80%\s+Достигнут/);
    assert.match(await screen.innerText(),/До 90%\s+≈ 10 дн\./);
    await refresh("critical");
    await waitLevel(9000,"critical");
    assert.match(await screen.innerText(),/До 90%\s+Достигнут/);
    await refresh("external");
    await screen.locator('[data-admin-storage-capacity="unavailable"]').waitFor();
    assert.match(await screen.innerText(),/Ёмкость базы \(всего\)\s+—/);
    assert.match(await screen.innerText(),/До 90%\s+—/);
    assert.equal(await progress.count(),0);
    assert.equal(await screen.locator("[data-storage-level]").count(),0,"unrelated full app filesystem has no database warning");
    assert.match(await screen.innerText(),/Свободно\s+4\.6 GiB/);
    await refresh("test");
    await screen.locator('[data-admin-storage-test="true"]').waitFor();
    await waitLevel(8000,"warning");
    assert.equal(await screen.locator('[data-admin-storage-capacity="database"]').getAttribute("data-admin-storage-capacity-source"),"test_fixture");
    assert.match(await screen.innerText(),/Всего\s+50\.0 GB/);
    assert.match(await screen.innerText(),/Занято\s+40\.0 GB/);
    assert.match(await screen.innerText(),/Свободно\s+10\.0 GB/);
    assert.doesNotMatch(await screen.innerText(),/4\.6 GiB|Neon|Квота/);
    assert.match(await screen.innerText(),/До 80%\s+Достигнут/);
    assert.match(await screen.innerText(),/До 90%\s+≈ 50 дн\./);
    await refresh("test-full");
    await waitLevel(10000,"critical");
    assert.match(await screen.innerText(),/Свободно\s+0 B/);
    assert.match(await screen.innerText(),/До 90%\s+Достигнут/);
    await refresh("empty");
    await page.waitForFunction(()=>document.querySelector('[data-admin-storage-section="database"] strong:last-child')?.textContent?.trim()==="—");
    assert.equal(await progress.count(),0);
    await refresh("warning");
    await waitLevel(8000,"warning");
    await screen.getByText("Обновление…",{exact:true}).waitFor({state:"hidden"});
    const confirmed=await screen.innerText();
    await refresh("unavailable");
    await screen.getByText("Последний подтверждённый срез",{exact:true}).waitFor();
    await waitLevel(8000,"warning");
    const stale=await screen.innerText();
    assert.ok(stale.includes(confirmed),"same verified owner retains last confirmed server sample on transport outage");
    assert.deepEqual(storageCalls.writes,[]);
    console.log("ADMIN_STORAGE_READONLY_PARITY_PASS local=below80,80,90 external=unknown TEST=50GB,full empty=unknown stale=confirmed widths=320,390,1280 no_write=true");
  } finally { await system.close(); }
  }

}
export function verifyAdminStorageParity(options){
  return verifyAdminPanelCardParity({...options,storageOnly:true});
}
