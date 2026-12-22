import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { noteTutorialRegistration, readTutorialProgress, writeTutorialProgress } from "../../../frontend/src/features/tutorial/tutorial-state.ts";
import { tutorialCopy } from "../../../frontend/src/features/tutorial/tutorial-copy.ts";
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
  }finally{globalThis.window=previous;}
});
test("all 22 effective editions have every opening tutorial key",()=>{
  const editions=["en","da","nl","fil","fr","de","hi","id","it","ja","ko","ms","pl","pt-PT","pt-BR","ru","es","sw","th","tr","uk","vi"];
  const keys=["launch","welcome","profile","name","photo","balance","finish","signin","next","skip","close"];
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
  const faq=read("frontend/src/pages/faq.tsx");
  assert.match(faq,/leadingAction=\{<TutorialLaunchButton lang=\{ctx\.lang\} appearance="index"/);
  assert.match(faq,/leadingAction=\{<TutorialLaunchButton lang=\{ctx\.lang\} appearance="tree"/);
  assert.match(host,/data-faq-index-position="0"/);
  assert.doesNotMatch(read("frontend/src/components/profile/ProfileUsernameEditor.tsx"),/tutorialProfileSaved/);
  assert.doesNotMatch(read("frontend/src/components/profile/AvatarPreferenceEditor.tsx"),/tutorialProfileSaved/);
});
