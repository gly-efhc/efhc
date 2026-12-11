import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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
const network = {GENESIS_WALLET_CHAIN:"-239",requireGenesisJsonRpcEndpoint:()=>{}};
const owner = new Address(0,Buffer.alloc(32,1));
const master = new Address(0,Buffer.alloc(32,2));
const receiver = new Address(0,Buffer.alloc(32,3));
const jettonWallet = new Address(0,Buffer.alloc(32,4));
const args = {endpoint:"fixture",ownerAddress:owner.toRawString(),jettonMasterAddress:master.toRawString(),
  senderJettonWallet:jettonWallet.toString(),amountEfhc:"100.00000001",attachedGramNano:"50000000"};
function funds(jettonBalance, gramBalance, ownerResult = owner, masterResult = master) {
  return load("lib/ton/direct-deposit-funds.ts",{
    "@ton/core":{Address}, "@ton/ton":{TonClient:class{
      async runMethod(address,method) {
        assert.ok(address.equals(jettonWallet)); assert.equal(method,"get_wallet_data");
        const addresses=[ownerResult,masterResult]; return {stack:{readBigNumber:()=>jettonBalance,readAddress:()=>addresses.shift()}};
      }
      async getBalance(address){assert.ok(address.equals(owner));return gramBalance;}
    }}, "./testnet-guard":network,"./units":units,
  });
}
test("EFHC and GRAM balances are distinct, with exact D8 and nanoGRAM comparisons",async()=>{
  await funds(10000000001n,50000000n).assertDirectDepositFunds(args);
  await assert.rejects(funds(10000000000n,50000000n).assertDirectDepositFunds(args),/EFHC_JETTON_INSUFFICIENT_FUNDS/);
  await assert.rejects(funds(10000000001n,49999999n).assertDirectDepositFunds(args),/GRAM_INSUFFICIENT_FUNDS/);
  await assert.rejects(funds(10000000001n,50000000n,receiver).assertDirectDepositFunds(args),/EFHC_JETTON_MASTER_MISMATCH/);
});
test("decode real BOC: 100.00000001 EFHC is not a native GRAM transfer",async()=>{
  const core={"Address":Address,"beginCell":beginCell,"toNano":toNano};
  const builder=load("lib/ton/jetton-transfer-builder.ts",{"@ton/core":core,"@ton/ton":{}, "./testnet-guard":network});
  const deposit=load("lib/ton/efhc-deposit-transfer.ts",{"@ton/core":core,"./units":units,
    "./jetton-transfer-builder":{...builder,resolveSenderJettonWallet:async()=>jettonWallet.toString({bounceable:true})}});
  const tx=await deposit.buildEfhcDirectDepositTx({endpoint:"fixture",senderOwnerAddress:owner.toRawString(),
    receiverOwnerAddress:receiver.toRawString(),jettonMasterAddress:master.toRawString(),amountEfhc:args.amountEfhc,
    payloadText:"EFHC:GID:0000003101",feeMessageTonAmount:"50000000",forwardTonAmount:"1"});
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
