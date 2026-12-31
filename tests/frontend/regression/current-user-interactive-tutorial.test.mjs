import { loadTestModule } from "../helpers/test-compiler.mjs";
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import {createHash} from "node:crypto";
const { noteTutorialRegistration, noteTutorialFirstEntry, readTutorialProgress, writeTutorialProgress, hasGuestTutorialCompletion, markGuestTutorialCompletion, canStartPreAuthTutorial, TUTORIAL_STEPS } = loadTestModule(new URL("../../../frontend/src/features/tutorial/tutorial-state.ts", import.meta.url));
const { tutorialCopy } = loadTestModule(new URL("../../../frontend/src/features/tutorial/tutorial-copy.ts", import.meta.url));
const read=(path)=>fs.readFileSync(new URL("../../../"+path,import.meta.url),"utf8");
test("only a server registration creates an opening tutorial; progress is isolated",()=>{
  const backing=new Map();
  const previous=globalThis.window;
  globalThis.window={localStorage:{getItem:key=>backing.get(key)??null,setItem:(key,value)=>backing.set(key,value)},dispatchEvent:()=>true};
  try{
    const first="0000019001",second="0000019002";
    noteTutorialRegistration(first,"existing_identity");
    assert.equal(readTutorialProgress(first),null);
    noteTutorialRegistration(first,"registered");
    assert.deepEqual(readTutorialProgress(first),{step:"welcome",status:"active"});
    assert.equal(readTutorialProgress(second),null);
    writeTutorialProgress(first,"photo","active");
    noteTutorialRegistration(first,"registered");
    assert.equal(readTutorialProgress(first).step,"photo");
    const existingKey=[...backing.keys()][0];
    backing.set(existingKey,JSON.stringify({step:"language",status:"active"}));
    assert.equal(readTutorialProgress(first).step,"balance");
    writeTutorialProgress(first,"finish","finished");
    noteTutorialRegistration(first,"registered");
    assert.equal(readTutorialProgress(first).status,"finished");
    noteTutorialRegistration("0000000000","registered");
    assert.equal(readTutorialProgress("0000000000"),null);
    noteTutorialFirstEntry(second,false);
    assert.equal(readTutorialProgress(second),null);
    noteTutorialFirstEntry(second,true);
    assert.deepEqual(readTutorialProgress(second),{step:"welcome",status:"active"});
    writeTutorialProgress(second,"finish","finished");
    noteTutorialFirstEntry(second,true);
    assert.equal(readTutorialProgress(second).status,"finished");
    noteTutorialFirstEntry("0000000000",true);
    assert.equal(readTutorialProgress("0000000000"),null);
  }finally{globalThis.window=previous;}
});
test("all 22 effective editions retain opening and sign-in control keys",()=>{
  const editions=["en","da","nl","fil","fr","de","hi","id","it","ja","ko","ms","pl","pt-PT","pt-BR","ru","es","sw","th","tr","uk","vi"];
  const keys=["launch","welcome","profile","name","photo","balance","signin","next","skip","close","welcomeReady","loading","loadError","retry","navigationError"];
  for(const locale of editions)for(const key of keys){
    const value=tutorialCopy(locale.startsWith("pt-")?"pt":locale,locale.startsWith("pt-")?locale:null,"tutorial."+key);
    assert.ok(value.trim()&&value!=="tutorial."+key,locale+" "+key);
  }
  assert.notEqual(tutorialCopy("pt","pt-PT","tutorial.welcome"),tutorialCopy("pt","pt-BR","tutorial.welcome"));
});
test("the tour does not introduce financial actions or a second login flow",()=>{
  const host=read("frontend/src/features/tutorial/TutorialHost.tsx");
  assert.doesNotMatch(host,/target\.click\(\)|tutorialProfileSaved|TUTORIAL_PROFILE_SAVED_EVENT/);
  assert.match(host,/const showLanguage=guide\.step==="welcome"/);
  assert.match(host,/className=\{styles\.skip\}[\s\S]*className=\{styles\.next\}/);
  assert.doesNotMatch(host,/apiRequest|mutateAsync|requestTonAccountLoginChallenge|loginTelegram|payCheckout|openWalletConnect/);
  const auth=read("frontend/src/auth/AuthSessionProvider.tsx");
  assert.equal((auth.match(/noteTutorialRegistration\(context\.global_id, issued\.account_outcome\)/g)||[]).length,2);
  assert.match(auth,/noteTutorialFirstEntry\(context\.global_id, issued\.tutorial_first_entry === true\)/);
  const faq=read("frontend/src/pages/faq.tsx");
  assert.match(faq,/leadingAction=\{<TutorialLaunchButton lang=\{ctx\.lang\} appearance="index"/);
  assert.match(faq,/leadingAction=\{<TutorialLaunchButton lang=\{ctx\.lang\} appearance="tree"/);
  assert.match(host,/data-faq-index-position="0"/);
  assert.doesNotMatch(read("frontend/src/components/profile/ProfileUsernameEditor.tsx"),/tutorialProfileSaved/);
  assert.doesNotMatch(read("frontend/src/components/profile/AvatarPreferenceEditor.tsx"),/tutorialProfileSaved/);
});

test("legacy progress and route compatibility remain read-only",()=>{
  const before=(a,b)=>assert.ok(TUTORIAL_STEPS.indexOf(a)>=0&&TUTORIAL_STEPS.indexOf(a)<TUTORIAL_STEPS.indexOf(b),a+" before "+b);
  before("balanceDetails","panelPurpose");
  before("tasks","activation");
  before("referrals","activation");
  before("wallet","deposit");
  before("deposit","activation");
  before("hub","shop");
  before("shop","activation");
  before("activation","portfolio");
  before("portfolio","energy");
  before("energy","exchange");
  before("exchange","withdraw");
  before("wallet","withdraw");
  before("withdraw","history");
  before("ranks","faqHelp");
  const path=read("frontend/src/features/tutorial/tutorial-route.ts");
  assert.match(path,/shop:\{path:"\/shop"/);
  assert.match(path,/wallet:\{path:"\/web-profile",section:"wallet"/);
  assert.match(path,/deposit:\{selector:'\[data-action="Deposit"\]'/);
  assert.doesNotMatch(path,/https?:\/\//);
  const host=read("frontend/src/features/tutorial/TutorialHost.tsx");
  assert.doesNotMatch(host,/\.click\(\)|apiRequest|openWalletConnect|payCheckout/);
  assert.match(host,/props.onThemePreview/);
  assert.match(read("frontend/src/components/interface-settings/GlobalThemeControl.tsx"),/disabled=\{tutorialPreview\}/);
  assert.match(read("frontend/src/features/tutorial/tutorial.module.css"),/color-mix\(in srgb,#000 95%,var\(--tutorial-accent\) 5%\)/);
});
test("legacy chapter dictionaries retain compatibility keys",()=>{
  const editions=["en","da","nl","fil","fr","de","hi","id","it","ja","ko","ms","pl","pt-PT","pt-BR","ru","es","sw","th","tr","uk","vi"];
  const base=["welcome","profile","name","photo","balance"];
  const expected=TUTORIAL_STEPS.filter(step=>!base.includes(step)).map(step=>"tutorial."+(step==="finish"?"finishAll":step)).concat(["tutorial.portfolioEmpty","tutorial.myReferralsEmpty","tutorial.requestsEmpty"],TUTORIAL_STEPS.map(step=>"tutorial.title."+step)).sort();
  for(const l of editions){
    const copy=JSON.parse(read("frontend/src/features/tutorial/chapters/"+l+".json"));
    assert.deepEqual(Object.keys(copy).sort(),expected,l);
    assert.ok(Object.values(copy).every(value=>typeof value==="string"&&value.trim()),l);
  }
});

test("tutorial owns its root, language and route state; the app shell only mounts its public boundary",()=>{
  const app=read("frontend/src/pages/_app.tsx");
  assert.match(app,/import \{ TutorialRoot \} from "\.\.\/features\/tutorial"/);
  assert.doesNotMatch(app,/TutorialHost|tutorialThemePreview|TUTORIAL_TARGETS|tutorialCopy/);
  const root=read("frontend/src/features/tutorial/TutorialRoot.tsx");
  assert.match(root,/TutorialThemePreviewContext\.Provider/);
  const auth=read("frontend/src/auth/AuthSessionProvider.tsx");
  assert.match(auth,/features\/tutorial\/registration-bridge/);
  const route=read("frontend/src/features/tutorial/tutorial-route.ts");
  assert.match(route,/data-exchange-amount-input="kwh"/);
  assert.match(route,/data-withdraw-amount-input="efhcm-main-only"/);
});

test("tutorial always offers language at welcome and keeps failed navigation retryable",()=>{
  const host=read("frontend/src/features/tutorial/TutorialHost.tsx");
  assert.match(host,/const showLanguage=guide\.step==="welcome";/);
  assert.match(host,/const step=failedStep\?\?/);
  assert.match(host,/Math\.max\(aboveRoom,belowRoom\)>=156/);
  assert.match(host,/window\.visualViewport/);
  assert.match(host,/disabled=\{navigating\}/);
  assert.match(host,/tutorial\.navigationError/);
});

test("tutorial uses the effective app language and regional Portuguese edition",()=>{
  const app=read("frontend/src/pages/_app.tsx");
  const root=read("frontend/src/features/tutorial/TutorialRoot.tsx");
  assert.match(app,/settings=\{settings\} lang=\{lang\} locale=\{props\.portugueseLocale\}/);
  assert.match(root,/lang=\{props\.lang\} locale=\{props\.locale\}/);
  assert.doesNotMatch(root,/settings\.portuguese_locale|settings\.lang/);
});


test("FAQ manual replay cannot drop a click during shell startup",()=>{
  const root=read("frontend/src/features/tutorial/TutorialRoot.tsx");
  const host=read("frontend/src/features/tutorial/TutorialHost.tsx");
  assert.match(root,/TutorialLaunchReadyContext\.Provider value=\{props\.ready&&!props\.disabled\}/);
  assert.equal((host.match(/disabled=\{!ready\} data-tutorial-launch="faq"/g)||[]).length,2);
  assert.match(host,/const ready=useTutorialLaunchReady\(\)/);
});

test("all guided editions use exactly 44 OWNER-approved steps; legacy state remains readable",()=>{
  const text=read("frontend/src/features/tutorial/tutorial-russian.ts");
  const steps=JSON.parse(text.match(/RUSSIAN_TUTORIAL_STEPS = (\[[^\n]+\]) as const/)[1]);
  const copy=JSON.parse(read("frontend/src/features/tutorial/tutorial-russian-copy.json"));
  assert.equal(steps.length,44);
  assert.deepEqual(Object.keys(copy.steps),steps);
  for(const excluded of ["shop","shopOrders","activeReferrals","inactiveReferrals","primaryWallet","withdrawMax","myRank","themes","saveAppearance","activation"])assert.ok(!steps.includes(excluded),excluded);
  for(const key of ["panelsNav","socialInvite","activePanels","archivePanels","mainBalance","bonusBalance","exchangeMax","exchangeSubmit","withdrawSubmit","hub"])assert.ok(steps.includes(key),key);
  assert.equal(steps[steps.indexOf("activ")+1],"vip");
  assert.doesNotMatch(text,/RUSSIAN_TUTORIAL_DELAY_MS/);
  assert.match(text,/ru-guided-manual/);
  assert.doesNotMatch(JSON.stringify(copy.steps),/можно/i);
  assert.match(copy.steps.panelPurpose.body,/100 EFHC.*180 дней.*EFHCb.*EFHCm/);
  assert.match(copy.steps.referrals.body,/каждого нового реферала начисляется бонус 0,1 EFHCb после активации им первой панели/);
  assert.match(copy.steps.referrals.body,/10 000 прямых рефералов/);
  assert.equal(steps[steps.indexOf("referrals")+1],"socialInvite");
  assert.match(copy.steps.deposit.body,/EFHC \(Energy for Humanity Coin\)/);
  assert.ok(text.includes(JSON.stringify('[data-action="HUB"]')));
  assert.ok(text.includes('"finish": {\n    "path": "/"'));
  assert.doesNotMatch(text,/\/browser-shop/);
  assert.equal(TUTORIAL_STEPS.length,32,"legacy registration and progress schema stays readable");
  assert.equal(createHash("sha256").update(read("frontend/src/features/tutorial/tutorial-russian-copy.json"),"utf8").digest("hex"),"650a5ce7ae32217c96fced29adb0379b898f3cdb21768dc550ea92d6fa31f4a1","OWNER-approved Russian canon must remain byte-identical");
  assert.match(copy.steps.templates.body,/⚙️.*🌐.*✓/);
  const host=read("frontend/src/features/tutorial/TutorialHost.tsx");
  assert.doesNotMatch(host,/setTimeout|setPaused|RUSSIAN_TUTORIAL_DELAY_MS/);
  assert.match(host,/onClick=\{event=>\{if\(!guidedMode\|\|waitingForCopy\|\|guide\.step==="welcome"/);
  assert.match(host,/const steps:readonly GuideStep\[\]=guidedMode\?RUSSIAN_TUTORIAL_STEPS:TUTORIAL_STEPS/);
  assert.match(host,/guide\.mode!=="signin"/);
  assert.match(host,/if\(!guide\|\|busy\.current\|\|navigating\|\|waitingForCopy\)return/);
  assert.match(host,/loadGuidedCopy\(guide\.language\.lang,guide\.language\.portuguese\)/);
  assert.match(host,/target\.closest\("button,input,textarea,select,a,/);
  assert.match(host,/controls\.cancel/);
  assert.match(host,/readRussianTutorialProgress/);
  assert.match(host,/props\.selectLanguage\(lang,locale\)/);
  assert.match(host,/onPortfolioPreview/);
});

test("Shared guided focus follows actual contours without enabling the username editor",()=>{
  const host=read("frontend/src/features/tutorial/TutorialHost.tsx");
  const route=read("frontend/src/features/tutorial/tutorial-russian.ts");
  const profile=read("frontend/src/features/profile/WebProfilePage.tsx");
  assert.match(host,/getComputedStyle\(target\)\.borderRadius/);
  assert.match(host,/borderRadius:bounds\.radius/);
  assert.match(route,/highlightPaddingY": 4/);
  assert.match(profile,/data-tutorial-username-preview="true">\s*<input[^>]*disabled readOnly/);
  assert.match(profile,/data-tutorial-global-id-label="true"[^>]*>Global ID<\/span>/);
});


test("Shared guided tutorial anchors exact activation, Energy, progress, status, history and FAQ surfaces",()=>{
 const route=read("frontend/src/features/tutorial/tutorial-russian.ts");
 for(const token of ['[data-panel-activation-cta="100-efhc"]','.efhc-energy-stage','.efhc-energy-progress-track[data-progress-canon="true"]','[data-history-filters="bank-pages"]','.efhc-faq-search-control > div:first-child']) assert.ok(route.includes(JSON.stringify(token)),token);
 assert.equal((route.match(/"outline": false/g)||[]).length,3);
 const css=read("frontend/src/features/tutorial/tutorial.module.css");
 assert.match(css,/\.backdrop :global\(\.efhc-compact-language-picker_menu\)/);
 assert.match(css,/background-color:var\(--tutorial-surface\)!important/);
 assert.match(css,/\.highlight\[data-outline="none"\]\{border:0/);
});

test("all 22 guided dictionaries carry all 44 canonical titles and descriptions with exact financial constants",()=>{
  const editions=["en","da","nl","fil","fr","de","hi","id","it","ja","ko","ms","pl","pt-PT","pt-BR","ru","es","sw","th","tr","uk","vi"];
  const loader=read("frontend/src/features/tutorial/guided-copy.ts");
  const route=read("frontend/src/features/tutorial/tutorial-russian.ts");
  const steps=JSON.parse(route.match(/RUSSIAN_TUTORIAL_STEPS = (\[[^\n]+\]) as const/)[1]);
  const canon=JSON.parse(read("frontend/src/features/tutorial/tutorial-russian-copy.json"));
  assert.equal(steps.length,44);
  const all={};
  for(const edition of editions){
    const copy=edition==="ru"?canon:JSON.parse(read("frontend/src/features/tutorial/guided-copy/"+edition+".json"));
    if(edition!=="ru")assert.ok(loader.includes('import("./guided-copy/'+edition+'.json")'),edition+" loaded");
    assert.deepEqual(Object.keys(copy.steps),steps,edition);
    assert.deepEqual(Object.keys(copy.controls).sort(),Object.keys(canon.controls).sort(),edition+" controls");
    for(const [step,{title,body}] of Object.entries(copy.steps)){
      assert.ok(typeof title==="string"&&title.trim()&&typeof body==="string"&&body.trim(),edition+" "+step);
      assert.doesNotMatch(title+" "+body,/tutorial\./,edition+" "+step);
    }
    assert.ok(Object.values(copy.controls).every(v=>typeof v==="string"&&v.trim()),edition);
    for(const token of ["100 EFHC","180","EFHCb","EFHCm"])assert.ok(copy.steps.panelPurpose.body.includes(token),edition+" activation "+token);
    assert.match(copy.steps.referrals.body,/0[.,]1\s*EFHCb/,edition);
    assert.match(copy.steps.referrals.body,/10[,. \u00a0\u202f]?000/,edition);
    assert.match(copy.steps.deposit.body,/Energy for Humanity Coin/);
    assert.match(copy.steps.deposit.body,/1:1/);
    assert.match(copy.steps.withdraw.body,/10 EFHCm/);
    assert.match(copy.steps.exchange.body,/EFHCm/);
    assert.match(copy.steps.vip.body,/EFHC VIP NFT/,edition);
    assert.match(copy.steps.vip.body,/100/,edition);
    assert.match(copy.steps.vip.body,/BASE/,edition);
    assert.doesNotMatch(copy.steps.vip.body,/×2/,edition);
    const chapter=JSON.parse(read("frontend/src/features/tutorial/chapters/"+edition+".json"));
    assert.equal(chapter["tutorial.vip"],copy.steps.vip.body,edition+" VIP copy");
    if(edition!=="ru")assert.notEqual(copy.steps.welcome.body,canon.steps.welcome.body,edition);
    all[edition]=copy;
  }
  assert.notDeepEqual(all["pt-PT"],all["pt-BR"],"regional Portuguese is independently adapted");
  assert.match(loader,/edition==="pt-BR"|locale==="pt-BR"/);
});


test("only settled ownerless production shell may automatically open pre-auth tutorial",()=>{
  for(const [owner,status,demo,displayOwner,expected] of [
    [null,"anonymous",false,false,true], [null,"error",false,false,true],
    [null,"restoring",false,false,false], [null,"authenticating",false,false,false],
    [null,"authenticated",false,false,false], [null,"anonymous",true,false,false],
    [null,"anonymous",false,true,false], [null,"error",false,true,false],
    ["0000012345","authenticated",false,true,false],
  ]) assert.equal(canStartPreAuthTutorial(owner,status,demo,displayOwner),expected,status);
  const host=read("frontend/src/features/tutorial/TutorialHost.tsx");
  const root=read("frontend/src/features/tutorial/TutorialRoot.tsx");
  assert.match(root,/hasDisplayOwner=\{displayOwner!==null\}/);
  assert.match(root,/const displayOwner=useAuthOwnerGlobalId\(\)/);
  assert.match(host,/const preAuthGuest=canStartPreAuthTutorial\(props\.owner,props\.authStatus,props\.demo,props\.hasDisplayOwner\)/);
  assert.match(host,/router\.pathname!=="\/" && router\.pathname!=="\/app"/);
  assert.match(host,/start\(preAuthGuest\?"guest":"manual"\)/);
  assert.match(host,/guide\.owner!==props\.owner \|\| guestDisplayOwnerChanged/);
  assert.doesNotMatch(host,/void start\("signin"\)/);
  assert.doesNotMatch(host,/requestAuthSession|issueSession|storeAuthSession|setAuthSession|createAccount|requestTonAccountLoginChallenge/);
});

test("a new TEST browser guest starts the full guide without becoming a signed account",()=>{
  const state=new Map(), previous=globalThis.window;
  globalThis.window={localStorage:{getItem:key=>state.get(key)??null,setItem:(key,value)=>state.set(key,value)}};
  try {
    assert.equal(hasGuestTutorialCompletion(),false);
    assert.equal(readTutorialProgress("0000000000"),null);
    markGuestTutorialCompletion();
    assert.equal(hasGuestTutorialCompletion(),true);
    assert.equal(state.get("efhc.tutorial.guest.completed"),"1");
    assert.equal(state.size,1);
    const host=read("frontend/src/features/tutorial/TutorialHost.tsx");
    assert.match(host,/!props\.demo \|\| !props\.guest \|\| props\.owner/);
    assert.match(host,/void start\("guest"\)/);
    assert.match(host,/guide\.mode!=="signin"/);
    assert.match(read("frontend/src/features/tutorial/TutorialRoot.tsx"),/currentDemoSessionScope\(\)==="guest"/);
  }finally{globalThis.window=previous;}
});
