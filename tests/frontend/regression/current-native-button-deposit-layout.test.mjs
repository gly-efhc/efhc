import test from "node:test";
import assert from "node:assert/strict";
import {readFileSync,readdirSync} from "node:fs";
import ts from "typescript";
const src=new URL("../../../frontend/src/",import.meta.url);
const read=p=>readFileSync(new URL(p,src),"utf8");
test("no component directly shows or restores a Telegram native Continue button",()=>{
  const scan=(dir)=>{for(const e of readdirSync(dir,{withFileTypes:true})){
    const url=new URL(e.name+(e.isDirectory()?"/":""),dir);
    if(e.isDirectory())scan(url);
    else if(/\.[jt]sx?$/.test(e.name)&&!url.pathname.endsWith("/lib/telegram.ts"))
      assert.doesNotMatch(readFileSync(url,"utf8"),/\b(?:MainButton|SecondaryButton)\s*(?:\?\.)?\.?\s*(?:show|setParams|setText)\s*(?:\?\.)?\s*\(/,url.pathname);
  }};scan(src);
  assert.doesNotMatch(read("components/Layout.tsx"),/restoreTelegramMainButtonAfterWalletModal/);
  assert.match(read("pages/_app.tsx"),/installTelegramNativeButtonPolicy\(\)/);
});
test("native buttons remain hidden by default and unowned helpers cannot resurrect Continue",()=>{
  const source=read("lib/telegram.ts");
  const start=source.indexOf("let nativeMainButtonOwner:");
  const end=source.indexOf("export function telegramMainButtonOnClick",start);
  const js=ts.transpileModule(source.slice(start,end),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
  const calls=[];const button=name=>({isVisible:true,hide(){this.isVisible=false;calls.push(name+":hide")},show(){this.isVisible=true;calls.push(name+":show")}});
  const tg={MainButton:button("main"),SecondaryButton:button("secondary")};
  const mod={exports:{}};
  new Function("module","exports","getTelegramWebApp",js)(mod,mod.exports,()=>tg);
  mod.exports.reconcileTelegramNativeButtons();
  mod.exports.telegramMainButtonSet({text:"Continue",show:true});
  assert.equal(tg.MainButton.isVisible,false);
  assert.equal(tg.SecondaryButton.isVisible,false);
  assert.deepEqual(calls,["secondary:hide","main:hide"]);
});
test("reference direct deposit uses centered compact geometry, not generic bottom sheet",()=>{
  const css=read("styles/direct-deposit-dialog.css");
  assert.match(css,/data-modal-reference-layout="deposit"/);
  assert.match(css,/place-items: center/);
  assert.match(css,/width: min\(100%, 390px\)/);
  assert.match(css,/max-height: min\(82dvh, 700px\)/);
  assert.match(css,/padding: \.9rem/);
  assert.match(css,/min-height: 2\.7rem/);
  assert.match(read("pages/_app.tsx"),/styles\/direct-deposit-dialog.css/);
  assert.match(read("components/DepositModal.tsx"),/referenceLayout="deposit"/);
});
