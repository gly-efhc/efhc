import { compileTestSource } from "../helpers/test-compiler.mjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
const file = name => readFileSync(new URL("../../../frontend/src/" + name, import.meta.url), "utf8");
function load(name, deps = {}) {
  const mod = {exports:{}};
  new Function("module", "exports", "require", compileTestSource(file(name)))(mod, mod.exports, id => {
    if (!Object.hasOwn(deps,id)) throw Error(id);
    return deps[id];
  });
  return mod.exports;
}
const challenge = load("lib/ton/ton-proof-challenge.ts");
const proof = load("lib/ton/ton-proof-handoff.ts", {"./ton-proof-challenge":challenge});
const drafts = load("lib/ton/direct-deposit-intent.ts");
const owner = "0000003288";
const hostname = "efhc.link";
const nonce = "aBcD1234_567890-12345678";
function token(overrides = {}) {
  const hint = {v:2,d:hostname,n:nonce,e:Math.floor(Date.now()/1000)+540,o:"opaque",c:"-239",...overrides};
  return "efhc_bind_recover."+Buffer.from(JSON.stringify(hint)).toString("base64url")+"."+"0".repeat(64);
}
const sdk = (payload, chain="-239") => ({account:{chain},connectItems:{tonProof:{proof:{payload}}}});
test("Signed SDK payload recovers only exact Mainnet binding hint; HMAC remains backend authority",()=>{
  const wire=token();
  const recovered=proof.recoverSignedBindingProof(sdk(wire),hostname);
  assert.equal(recovered.value.payload_token,wire);
  assert.equal(recovered.value.ton_proof_payload,wire);
  assert.equal(proof.bindingChallengeId(recovered,hostname),nonce);
  assert.equal(proof.bindingChallengeId({...recovered,value:{...recovered.value,payload_token:"different"}},hostname),null);
  for(const value of [token({d:"other.example"}),token({c:"-3"}),token({v:1}),token({n:"short"}),
    token({e:Math.floor(Date.now()/1000)-1}),token({e:Math.floor(Date.now()/1000)+5000}),
    wire+"x","x",wire.replace("efhc_bind_recover","efhc_login_recover")]) {
    assert.equal(proof.recoverSignedBindingProof(sdk(value),hostname),null);
  }
  assert.equal(proof.recoverSignedBindingProof(sdk(wire,"-3"),hostname),null);
  assert.equal(proof.recoverSignedBindingProof(sdk(wire),"other.example"),null);
  assert.equal(proof.recoverSignedBindingProof({account:{chain:"-239"}},hostname),null);
});
test("Compact proof preserves one-shot recovery without an oversized SDK payload",()=>{
  const expiry=Math.floor(Date.now()/1000)+540;
  const wire="efhc_bind_compact."+nonce+"."+expiry+"."+"a".repeat(64);
  assert.equal(Buffer.byteLength(wire,"utf8"),118);
  const recovered=proof.recoverSignedBindingProof(sdk(wire),hostname);
  assert.equal(recovered.value.domain,hostname);
  assert.equal(recovered.value.payload_token,wire);
  assert.equal(recovered.value.ton_proof_payload,wire);
  assert.equal(proof.bindingChallengeId(recovered,hostname),nonce);
  // Browser hint is not owner/domain authority: the server verifies the
  // full HMAC against the authenticated owner and canonical request domain.
  assert.equal(proof.recoverSignedBindingProof(sdk(wire,"-3"),hostname),null);
  for(const invalid of [wire+"x",wire.replace(nonce,"short"),wire.replace(String(expiry),String(expiry-700)),wire.replace(String(expiry),String(expiry+5000)),wire.replace("efhc_bind_compact","efhc_login_compact")]) {
    assert.equal(proof.recoverSignedBindingProof(sdk(invalid),hostname),null);
  }
  assert.equal(proof.bindingChallengeId({...recovered,value:{...recovered.value,payload_token:"different"}},hostname),null);
});
function storage(){
  const map=new Map();
  return {getItem:k=>map.get(k)??null,setItem:(k,v)=>map.set(k,v),removeItem:k=>map.delete(k),
    serialized:()=>[...map.values()].join("\n")};
}
test("unsigned direct intent restores only exact owner+host+amount+TTL and consumes only once",()=>{
  const state=storage();
  const original=drafts.startDirectDepositIntent(state,owner,hostname,"100.00000001");
  assert.ok(original);
  assert.equal(drafts.loadDirectDepositIntent(state,owner,hostname).amount,"100.00000001");
  assert.equal(drafts.loadDirectDepositIntent(state,"0000003289",hostname),null);
  const other=drafts.startDirectDepositIntent(state,"0000003289",hostname,"20");
  assert.ok(other);
  assert.equal(drafts.loadDirectDepositIntent(state,owner,hostname).id,original.id);
  assert.equal(drafts.clearDirectDepositIntent(state,other),true);
  assert.equal(drafts.loadDirectDepositIntent(state,owner,"other.example"),null);
  assert.equal(drafts.loadDirectDepositIntent(state,owner,hostname,Date.now()+700000),null);
  assert.equal(drafts.claimDirectDepositIntent(state,original,owner,hostname,original.amount),false);
  const slot=drafts.setDirectDepositLaunchSlot(state,original,"12345678-1234-4abc-8def-123456789abc");
  assert.ok(slot);
  const draft=drafts.setDirectDepositChallenge(state,slot,nonce);
  assert.ok(draft);
  assert.equal(drafts.setDirectDepositChallenge(state,draft,"x".repeat(24)),null);
  assert.equal(drafts.claimDirectDepositIntent(state,draft,owner,hostname,"100"),false);
  assert.equal(drafts.claimDirectDepositIntent(state,draft,"0000003289",hostname,draft.amount),false);
  assert.doesNotMatch(state.serialized(),/payload_token|signature|access_token|wallet_address|signed|boc/);
  assert.equal(drafts.claimDirectDepositIntent(state,draft,owner,hostname,draft.amount),true);
  assert.equal(drafts.claimDirectDepositIntent(state,draft,owner,hostname,draft.amount),false);
});
test("only current successful server bind issues ephemeral continuation; no repeat on reconnect or ambiguous outcome",()=>{
  const layout=file("components/Layout.tsx");
  const modal=file("components/DepositModal.tsx");
  assert.match(layout,/bindWallet\(effectiveProof\)/);
  assert.match(layout,/if \(!bound\?\.is_connected \|\| !sameTonAddress\(bound.wallet_address, bindAddress\)\)/);
  assert.match(layout,/restored.challenge === challenge/);
  assert.match(layout,/grant.revision !== getAuthSessionRevision\(\)/);
  assert.match(layout,/document.visibilityState !== "visible"/);
  assert.match(layout,/directContinuationRef.current = null;\s*setDirectContinuation\(null\);\s*const claimed = claimDirectDepositIntent/);
  assert.match(layout,/launch.slotId === direct.slotId/);
  assert.match(layout,/if \(authSession.status === "anonymous"\)/);
  assert.match(layout,/if \(!draft\) \{[\s\S]*?if \(!walletSession\) await openWalletConnect\("binding", false, false\)/);
  assert.match(modal,/props.claimContinuation\(grant, preparedDeposit.amount, preparedDeposit.senderAddress\)/);
  assert.match(modal,/walletsMe.isFetching \|\| !walletsMe.isSuccess/);
  assert.match(modal,/wallet.is_primary/);
  assert.match(modal,/props.onCancelIntent\(\);\s*sendPreparedDirectDeposit\(preparedDeposit\)/);
  assert.equal((modal.match(/sendTransaction\(ready.tx\)/g)||[]).length,1);
  assert.match(modal,/setManualStatusRequested\(true\)/);
});
