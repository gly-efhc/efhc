import assert from "node:assert/strict";

// The app, Next runtime and identity/snapshot hooks execute normally.
// Only Telegram's native bridge and the server responses are isolated.
export async function verifyTelegramNativeCache({browser,base,authSessionKey}) {
  const origin = new URL(base).origin;
  const owner = "0000000042", principal=111;
  const credential = "T".repeat(64);
  const snapshot = {
    profile:{global_id:owner,username:"Native Cache Owner",is_vip:false,has_activ:true,
      main_balance:"200.00000000",bonus_balance:"4.00000000",
      available_kwh:"12.00000000",total_generated_kwh:"6.00000000",
      gen_per_sec_base:"0.00000692",gen_per_sec_vip:"0.00000741"},
    panels:{active_count:2,total_generated_by_panels:"6.00000000",nearest_expire_at:null},
    exchange_preview:{ok:true,available_kwh:"12.00000000",max_exchangeable_kwh:"12.00000000",
      rate_kwh_to_efhc:"1.00000000",detail:""},
    meta:{server_now_iso:new Date().toISOString(),gen_per_sec_effective:"0.00001384",
      next_scheduler_eta_sec:0,fallback_task_id:null},
  };
  const contexts=[];
  const failures=[];
  let authReads=0,syncReads=0,issueCalls=0;
  async function launch(seed,online,id=principal) {
    const ctx=await browser.newContext({viewport:{width:390,height:844},serviceWorkers:"block"});
    contexts.push(ctx);
    await ctx.addInitScript(({seed,id})=>{
      window.__efhcNativeDeviceFixture={...seed};
      window.__efhcNativeInitialWebStorage={local:localStorage.length,session:sessionStorage.length};
      const values=window.__efhcNativeDeviceFixture;
      const user={id,username:"Native Cache Owner",first_name:"Native",language_code:"ru"};
      const native={
        getItem:(key,cb)=>setTimeout(()=>cb(null,values[key]??null),0),
        setItem:(key,value,cb)=>setTimeout(()=>{values[key]=value;cb?.(null,true);},0),
        removeItem:(key,cb)=>setTimeout(()=>{delete values[key];cb?.(null,true);},0),
      };
      window.Telegram={WebApp:{
        platform:"android",version:"9.0",isVersionAtLeast:()=>true,
        initData:new URLSearchParams({hash:"a".repeat(64),user:JSON.stringify(user)}).toString(),
        initDataUnsafe:{user},colorScheme:"dark",themeParams:{},
        ready(){},expand(){},onEvent(){},offEvent(){},
        DeviceStorage:native,
      }};
    },{seed,id});
    await ctx.route("**/*",async route=>{
      const req=route.request(), url=new URL(req.url()), method=req.method(), p=url.pathname;
      if(url.hostname==="telegram.org"&&p.endsWith("/telegram-web-app.js"))return route.fulfill({status:200,contentType:"application/javascript",body:"// Native bridge fixture supplied before app startup."});
      if(!p.startsWith("/api/")&&!p.includes("/api/"))return url.origin===origin?route.continue():route.abort();
      const headers={"access-control-allow-origin":origin,"access-control-allow-credentials":"true",
        "access-control-allow-methods":"GET, POST, OPTIONS",
        "access-control-allow-headers":"Authorization, Content-Type, X-Telegram-Init-Data, X-EFHC-Test-CSRF, X-Request-ID, Idempotency-Key"};
      if(method==="OPTIONS")return route.fulfill({status:204,headers});
      let body=null;
      if(online && method==="POST" && p.endsWith("/auth/telegram/session")){
        assert.ok(req.headers()["x-telegram-init-data"],"Telegram issue must reach the actual proof route");
        issueCalls++;
        body={provider:"telegram",global_id:owner,account_outcome:"existing_identity",
          session:{access_token:credential,token_type:"Bearer",expires_at:new Date(Date.now()+3600000).toISOString()}};
      } else if(online && method==="GET" && p.endsWith("/auth/session")){
        assert.equal(req.headers().authorization,"Bearer "+credential);
        authReads++;body={global_id:owner,provider:"telegram",roles:[]};
      } else if(online && method==="POST" && p.endsWith("/sync/me") && req.headers().authorization==="Bearer "+credential){
        syncReads++;body=snapshot;
      } else if(online && method==="GET" && p.endsWith("/user/me/panels-summary"))body=snapshot.panels;
      else if(online && method==="GET" && p.endsWith("/exchange/preview"))body=snapshot.exchange_preview;
      return route.fulfill({status:body===null?503:200,headers,contentType:"application/json",
        body:JSON.stringify(body??{detail:"ISOLATED_BACKEND_ASLEEP"})});
    });
    const tab=await ctx.newPage();
    tab.on("pageerror",e=>failures.push(String(e.message)));
    await tab.goto(base,{waitUntil:"domcontentloaded",timeout:30000});
    return {ctx,tab};
  }
  const waitEnergy=tab=>tab.waitForFunction(()=>{
    const text=s=>document.querySelector(s)?.textContent?.trim();
    const total=text(".efhc-energy-stage_value");
    return text('[data-energy-chip="active-panels"] strong')==="2" &&
      text('[data-energy-chip="generation-rate"] strong')==="0.00001384" &&
      total && Number(total)>=6 && Number(total)<6.5 &&
      document.querySelector('[data-header-balance-value="204.00000000"]');
  },null,{timeout:20000});
  try {
    const first=await launch({},true);
    await waitEnergy(first.tab);
    await first.tab.waitForFunction(()=>Object.values(window.__efhcNativeDeviceFixture).some(raw=>{
      const v=JSON.parse(raw);
      return v.cache?.entries?.some(e=>e.key?.[0]==="syncSnapshot"&&e.data?.profile?.total_generated_kwh==="6.00000000");
    }),null,{timeout:10000});
    const native=await first.tab.evaluate(()=>window.__efhcNativeDeviceFixture);
    assert.ok(authReads>0&&syncReads>0&&issueCalls>0,"snapshot was obtained through actual app auth and sync routes");
    assert.ok(!JSON.stringify(native).includes(credential)&&!JSON.stringify(native).includes("access_token"),"native cache must not carry bearer credentials");
    await first.ctx.close();
    // New context: no browser owner hint, no browser snapshot, no server response.
    const cold=await launch(native,false);
    await waitEnergy(cold.tab);
    const proof=await cold.tab.evaluate(key=>({initial:window.__efhcNativeInitialWebStorage,
      auth:sessionStorage.getItem(key)}),authSessionKey);
    assert.deepEqual(proof.initial,{local:0,session:0});
    assert.equal(proof.auth,null);
    await cold.ctx.close();
    assert.deepEqual(failures,[]);
    console.log("PWA_TELEGRAM_DEVICE_CACHE_COLD_REOPEN_PASS");
  } finally {
    for(const ctx of contexts)await ctx.close().catch(()=>undefined);
  }
}
