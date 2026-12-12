import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";
import { Address, Cell, beginCell, toNano } from "@ton/core";
const file = (p) => readFileSync(new URL("../../../frontend/src/" + p, import.meta.url), "utf8");
function load(p, dependencies) {
  const js = ts.transpileModule(file(p), { compilerOptions: { module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022 } }).outputText;
  const mod = {exports:{}};
  new Function("module","exports","require",js)(mod,mod.exports,n=>{ if(!Object.hasOwn(dependencies,n)) throw Error(n); return dependencies[n]; });
  return mod.exports;
}
const units = load("lib/ton/units.ts",{});
const constants = load("lib/ton/constants.ts",{});
const network = {GENESIS_WALLET_CHAIN:"-239",requireGenesisJsonRpcEndpoint:()=>{}};
const owner = new Address(0,Buffer.alloc(32,1));
const master = Address.parse(constants.EFHC_JETTON_MASTER_ADDRESS);
const receiver = new Address(0,Buffer.alloc(32,3));
const jettonWallet = new Address(0,Buffer.alloc(32,4));
const args = {endpoint:"fixture",ownerAddress:owner.toRawString(),jettonMasterAddress:master.toRawString(),
  senderJettonWallet:jettonWallet.toString(),amountEfhc:"100.00000001",attachedGramNano:"50000000"};
test("OWNER: prohibited deposit balance gate is physically absent",()=>{
  assert.equal(existsSync(new URL("../../../frontend/src/lib/ton/direct-deposit-funds.ts",import.meta.url)),false);
  assert.doesNotMatch(file("components/DepositModal.tsx"), /assertDirectDepositFunds|resolveSenderJettonBalance|direct-deposit-funds/);
});
test("decode real BOC: 100.00000001 EFHC is not a native GRAM transfer",async()=>{
  const core={"Address":Address,"beginCell":beginCell,"toNano":toNano};
  const builder=load("lib/ton/jetton-transfer-builder.ts",{"@ton/core":core,"@ton/ton":{}, "./testnet-guard":network});
  const deposit=load("lib/ton/efhc-deposit-transfer.ts",{"@ton/core":core,"./units":units,"./constants":constants,
    "./jetton-transfer-builder":{...builder,resolveSenderJettonWallet:async()=>jettonWallet.toString({bounceable:true})}});
  const tx=await deposit.buildEfhcDirectDepositTx({endpoint:"fixture",senderOwnerAddress:owner.toRawString(),
    receiverOwnerAddress:receiver.toRawString(),jettonMasterAddress:master.toRawString(),amountEfhc:args.amountEfhc,
    payloadText:"EFHC:GID:0000003101",feeMessageTonAmount:"50000000",forwardTonAmount:"1"});
  await assert.rejects(() => deposit.buildEfhcDirectDepositTx({
    endpoint:"fixture",senderOwnerAddress:owner.toRawString(),
    receiverOwnerAddress:receiver.toRawString(),jettonMasterAddress:new Address(0,Buffer.alloc(32,2)).toRawString(),
    amountEfhc:args.amountEfhc,payloadText:"EFHC:GID:0000003101",feeMessageTonAmount:"50000000",forwardTonAmount:"1"
  }), /EFHC_DEPOSIT_JETTON_MASTER_MISMATCH/);
  assert.equal(tx.network,"-239");
  assert.ok(Address.parse(tx.from).equals(owner));
  assert.equal(tx.messages.length,1);
  const m=tx.messages[0];
  assert.ok(Address.parse(m.address).equals(jettonWallet)); assert.equal(m.amount,"50000000");
  const body=Cell.fromBase64(m.payload).beginParse();
  assert.equal(body.loadUint(32),0x0f8a7ea5);
  assert.equal(body.loadUintBig(64),0n);
  assert.equal(body.loadCoins(),10000000001n);
  assert.ok(body.loadAddress().equals(receiver));
  assert.ok(body.loadAddress().equals(owner));
  assert.equal(body.loadBit(),false);
  assert.equal(body.loadCoins(),1n);
  assert.equal(body.loadBit(),true);
  const memo=body.loadRef().beginParse();
  assert.equal(memo.loadUint(32),0); assert.equal(memo.loadStringTail(),"EFHC:GID:0000003101");
});
