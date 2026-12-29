import assert from "node:assert/strict";
import test from "node:test";
import { createRequire } from "node:module";
import { compileTestSnippet } from "../helpers/test-compiler.mjs";
import { runInNewContext } from "node:vm";
import { existsSync, readFileSync } from "node:fs";
const read = path => readFileSync(new URL("../../../frontend/src/" + path, import.meta.url), "utf8");

test("Bank functions occupy the Logs card action and require a current authenticated Admin grant", () => {
  const bank = read("pages/admin/bank.tsx");
  assert.match(bank, /title="Логи Банка" actions=\{owner && adminAccess === "allowed"/);
  assert.match(bank, /auth.status === "authenticated"/);
  assert.match(bank, /cachedAdminView\(owner\)/);
  assert.match(bank, /functionsOwner === owner[\s\S]*?<AdminBankFunctionsModal/);
  assert.equal(existsSync(new URL("../../../frontend/src/pages/admin/emergency.tsx", import.meta.url)), false);
});

test("One Bank modal preserves confirmation, session and actual Mint/Burn request contract", async () => {
  const source = read("components/admin/AdminBankFunctionsModal.tsx");
  assert.equal((source.match(/<Modal\b/g) || []).length, 1);
  assert.doesNotMatch(source, /<AdminPromptModal/);
  assert.match(source, /confirm.trim\(\) === CONFIRM_PHRASE/);
  assert.match(source, /isAdminSessionCurrent\(session\) && cachedAdminView\(owner\) === "allowed"/);
  assert.match(source, /busyRef.current \|\| !ready \|\| !mode \|\| !current\(\)/);
  assert.match(source, /ADMIN_BANK_MINT_PATH : ADMIN_BANK_BURN_PATH/);
  assert.match(source, /ensureAdminBankMutationRequest\(\{ amount, reason: mode === "mint" \? MINT_DEFAULT_REASON : reason.trim\(\) \}\)/);
  assert.match(source, /"POST", \{ idempotencyKey, body, beforeSend: current \}/);
  assert.match(source, /if \(!result.ok\) throw/);
  // Qualified copy and the actual confirmation gate are operation-specific.
  const declarations = source.match(/^const (?:MINT|BURN)_(?:CONFIRM_PHRASE|DEFAULT_REASON) = .*;$/gm);
  assert.equal(declarations?.length, 4);
  const readySource = source.slice(source.indexOf("  const CONFIRM_PHRASE ="), source.indexOf("\n  function open("));
  const openSource = source.slice(source.indexOf("  function open("), source.indexOf("\n  function back("));
  for (const mode of ["mint", "burn"]) {
    const ownPhrase = mode === "mint" ? "ПОДТВЕРЖДАЮ ПЛАНОВУЮ ЭМИССИЮ" : "ПОДТВЕРЖДАЮ АВАРИЙНУЮ ОПЕРАЦИЮ";
    const otherPhrase = mode === "mint" ? "ПОДТВЕРЖДАЮ АВАРИЙНУЮ ОПЕРАЦИЮ" : "ПОДТВЕРЖДАЮ ПЛАНОВУЮ ЭМИССИЮ";
    let defaultReason = null, confirmReset = false;
    const setup = {
      mode, busyRef: {current:false}, bank: {}, current:()=>true,
      setMode:()=>{}, setReason:v=>{defaultReason=v;}, setConfirm:v=>{confirmReset=v==="";},
      setIdempotencyKey:()=>{}, newIdempotencyKey:()=>"new-key", setMessage:()=>{}, setError:()=>{},
    };
    runInNewContext(compileTestSnippet(declarations.join("\n")+"\n"+openSource)+"\nopen(mode);",setup);
    assert.equal(defaultReason,mode==="mint"?"Плановая эмиссия EFHC":"Аварийная корректировка запаса Банка EFHC");
    assert.equal(confirmReset,true);
    for (const phrase of ["",otherPhrase,ownPhrase]) {
      const ctx={mode,bank:{},current:()=>true,projected:"1.00000000",amount:"1",reason:defaultReason,confirm:phrase,idempotencyKey:"fixture"};
      assert.equal(runInNewContext(compileTestSnippet(declarations.join("\n")+"\n"+readySource)+"\nready;",ctx),phrase===ownPhrase);
    }
  }
  assert.ok(source.includes("Mint — плановая эмиссия"));
  assert.ok(source.includes("Плановая эмиссия выполнена."));
  // Execute the actual handler up to its network boundary. No live financial write.
  const validators = read("lib/api/generated/adminSeamValidators.ts");
  const schemaText = validators.match(/export const AdminBankMutationRequestSchema = z\.object\(\{[\s\S]*?\}\);/)[0];
  const validateText = validators.match(/export function ensureAdminBankMutationRequest\(value: unknown\) \{[\s\S]*?\n\}/)[0];
  const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES || new URL("../../../frontend/package.json", import.meta.url));
  const validate = runInNewContext(compileTestSnippet((schemaText+"\n"+validateText).replace(/^export /gm, "")) + "\nensureAdminBankMutationRequest", {z:require("zod").z});
  const handler = source.slice(source.indexOf("  async function execute()"), source.indexOf("\n  return (", source.indexOf("  async function execute()")));
  const code = compileTestSnippet(handler) + "\nexecute()";
  const openapi = JSON.parse(readFileSync(new URL("../../../backend/openapi/openapi.json", import.meta.url),"utf8"));
  const required = openapi.components.schemas.MintBurnRequest.required;
  const calls = [];
  let allowed = true;
  for (const mode of ["mint", "burn"]) {
    for (const permitted of [false, true]) {
      allowed = permitted;
      const idempotencyKey = "fixture-" + mode;
      const ctx = {
        busyRef:{current:false}, ready:true, mode, current:()=>allowed,
        setBusy:()=>{}, setError:()=>{},
        amount:"5000000.00000000", reason:"  Корректировка  ", idempotencyKey,
        MINT_DEFAULT_REASON:"Плановая эмиссия EFHC",
        ADMIN_BANK_MINT_PATH:"/admin/bank/mint", ADMIN_BANK_BURN_PATH:"/admin/bank/burn",
        ensureAdminBankMutationRequest:validate,
        adminApiRequest:async(path,method,options)=>{
          calls.push({path,method,options});
          throw new Error("captured before network");
        },
        adminUiErrorMessage:()=>"captured", t:()=>"",
      };
      const before = calls.length;
      await runInNewContext(code,ctx);
      assert.equal(calls.length,before+(permitted?1:0));
      if (!permitted) continue;
      const {path,method,options} = calls.at(-1);
      assert.equal(path,"/admin/bank/"+mode);
      assert.equal(method,"POST");
      for (const key of required) assert.ok(Object.hasOwn(options.body,key), "Missing server-required field: "+key);
      assert.equal(options.body.idempotency_key,options.idempotencyKey);
      assert.equal(options.idempotencyKey,idempotencyKey);
      assert.equal(options.body.amount,"5000000.00000000");
      assert.equal(options.body.reason,mode==="mint"?"Плановая эмиссия EFHC":"Корректировка");
      assert.equal(options.beforeSend(),true);
      allowed = false;
      assert.equal(options.beforeSend(),false);
    }
  }
});

test("Bank and planned Mint use one fixed centered themed modal with a static reason", () => {
  const source = read("components/admin/AdminBankFunctionsModal.tsx");
  const modal = read("components/ui/Modal.tsx");
  const css = read("styles/admin-primitives.css");
  assert.ok(source.includes('surface={mode === "burn" ? undefined : "admin-bank-functions"}'));
  assert.ok(source.includes('data-admin-bank-mint-amount={mode === "mint" ? "true" : undefined}'));
  assert.ok(source.includes('<span data-admin-bank-mint-reason="true">{MINT_DEFAULT_REASON}</span>'));
  assert.ok(modal.includes('if (props.surface === "admin-bank-functions") return;'));
  assert.ok(modal.includes('if (props.surface === "admin-bank-functions") reset();'));
  const scoped = css.split("/* ADM-02: center and fix Bank functions")[1].split("/* ADM-06:")[0];
  for (const rule of ["align-items:center!important", "backdrop-filter:blur(8px)", "border:1px solid var(--efhc-admin-canon-border-strong)!important", "transform:none!important", 'input.efhc-input[data-admin-bank-mint-amount="true"]']) assert.ok(scoped.includes(rule), rule);
});
