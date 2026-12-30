import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { createRequire } from "node:module";
import { compileTestSource } from "../helpers/test-compiler.mjs";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const source = readFileSync(new URL("../../../frontend/src/features/browser-shop/BrowserShopPage.tsx", import.meta.url), "utf8");
const runtime = sourceRuntime();
const { sameTonAddress } = runtime.load("lib/wallet-provider/primaryWalletRouting.ts");
const { normalizeTonConnectTx } = runtime.load("lib/ton/tonconnect-normalize.ts");
const { requireGenesisWalletNetwork, requireGenesisJsonRpcEndpoint, GENESIS_JSON_RPC_ENDPOINT } = runtime.load("lib/ton/testnet-guard.ts");
const { USDT_JETTON_MASTER_ADDRESS } = runtime.load("lib/ton/constants.ts");
const { buildUsdtTransferPlanFromBrowserShopIntent } = runtime.load("lib/ton/browser-shop-intent.ts");
const { buildJettonTransferTonConnectTx } = runtime.load("lib/ton/jetton-transfer-builder.ts");
const require = createRequire(process.env.EFHC_FRONTEND_DEPENDENCIES
  || new URL("../../../frontend/package.json", import.meta.url));
const { Address, Cell } = require("@ton/core");
const { WalletUserRejectedError, WalletAdapterUnavailableError } = runtime.load("lib/wallet-provider/types.ts");

// Execute the actual source closures with a fake SDK transport. No real
// wallet, provider registry, transaction signature or network is involved.
function slice(from, until) {
  const start = source.indexOf(from), end = source.indexOf(until, start);
  assert.ok(start >= 0 && end > start, "production source slice");
  return source.slice(start, end);
}
const PRIMARY = "0:" + "1".repeat(64);
const PAYER = "0:" + "2".repeat(64);
const MERCHANT = "0:" + "3".repeat(64);
const DELIVERY_OTHER = "0:" + "4".repeat(64);
const SENDER_JETTON = "0:" + "5".repeat(64);
const OWNER = "0000000001";
const TOKEN = "synthetic-shop-scope";
const selection = { item: {sku:"EFHC_PACKAGE_100",item_type:"EFHC_PACKAGE",status:"live",
  methods:{TON:{price:"10.00"}}}, method:"TON" };
const walletScopeCode = slice("function sameWalletScope(", "  useEffect(() => subscribeTonConnectConnectionEnd");
const effectsCode = compileTestSource(walletScopeCode + slice(
  "  useEffect(() => subscribeTonConnectConnectionEnd",
  "  useEffect(() => {\n    const scope = pendingWalletScope.current;\n    if (!scope) return;\n    const timeout"));
function flow({ execute=true, prepared=false, initialAddress="", desiredAddress="", unlinked=false, bindFails=false }={}) {
  const pendingWalletScope = {current:{token:TOKEN,owner:OWNER,tab:"shop",
    selection,execute,deliveryWalletAddress:"",initialAddress,sawDisconnect:!initialAddress,sawModalOpened:false,opening:false,expiresAt:Date.now()+60000,desiredAddress,proof:{ton_proof_payload:"synthetic"},binding:false}};
  let pending=true, listener, error="", phase="";
  const resumed=[], reopened=[], bound=[];
  let latest={token:TOKEN,owner:OWNER,tab:"shop",verifiedCheckoutOwner:true,walletAddress:"",walletChain:"-239"};
  const latestPrepaymentPayer={current:latest};
  function render({address="",modalOpened=false,ready=true,token=TOKEN,owner=OWNER,tab="shop",verified=true,chain="-239"}={}) {
    latest={token,owner,tab,verifiedCheckoutOwner:verified,walletAddress:address,walletChain:chain};
    latestPrepaymentPayer.current=latest;
    const bindings={pendingWalletScope,latestPrepaymentPayer,sameTonAddress,discardUnsignedShopReview:()=>{}, recoveredUnsignedReview:{current:true},
      token,scopedShopOwner:owner,activeTab:tab,verifiedCheckoutOwner:verified,
      pendingWalletConnection:pending,paymentWalletAddress:address,walletModalOpened:modalOpened,
      paymentSessionReady:ready&&!modalOpened&&Boolean(address),
      SHOP_PREPAYMENT_ENABLED:prepared,t:key=>key,
      useEffect:fn=>fn(),subscribeTonConnectConnectionEnd:fn=>{listener=fn;},
      setPendingWalletConnection:v=>{pending=v;},setCheckout:v=>{reopened.push(v);},
      setWalletTxPhase:v=>{phase=v;},setLocalError:v=>{error=v;},
      performExternalPayment:async (...args)=>{resumed.push(args);},
      deliveryWallets:unlinked?[]:[{wallet_address:PAYER},{wallet_address:PRIMARY}],
      proofEnvelope:()=>({wallet_app:"fixture"}), bindShopPaymentWallet:async()=>{bound.push(address);if(bindFails)throw new Error("uncertain");return {wallet_address:address};},
      profileQ:{refetch:async()=>({data:{global_id:OWNER,wallets:[{wallet_address:address,is_active:true,proof_verified:true}]}})},stillOwner:()=>true,setPayerChoice:()=>{},
    };
    Function(...Object.keys(bindings),effectsCode)(...Object.values(bindings));
  }
  return {render,connectionEnd:(...args)=>listener(...args),pending:()=>pending,
    scope:pendingWalletScope,resumed,reopened,bound,error:()=>error,phase:()=>phase};
}

test("disconnected explicit Pay waits until official SDK modal settles, then resumes exactly once with any wallet",()=>{
  const f=flow();
  f.render({address:PAYER,modalOpened:true});
  assert.equal(f.pending(),true);
  f.connectionEnd("cancelled",PAYER);
  assert.equal(f.pending(),true,"modal close race must not erase observed connection");
  f.render({address:PAYER});
  f.render({address:PAYER});
  assert.equal(f.pending(),false);
  assert.deepEqual(f.resumed,[[selection,PAYER,""]]);
});

test("foreign owner, expired/cancelled queue and explicit chooser never trigger payment",()=>{
  const foreign=flow();foreign.render({address:PAYER,owner:"0000000002"});
  assert.equal(foreign.pending(),false);assert.deepEqual(foreign.resumed,[]);
  const cancelled=flow();cancelled.render();cancelled.connectionEnd("cancelled","");
  cancelled.render({address:PAYER});
  assert.deepEqual(cancelled.resumed,[]);
  const failed=flow();failed.render();failed.connectionEnd("failed",PAYER);
  failed.render({address:PAYER});
  assert.deepEqual(failed.resumed,[]);
  const chooser=flow({execute:false,initialAddress:PRIMARY});
  chooser.render({address:PAYER,modalOpened:true});chooser.render({address:PAYER});
  assert.deepEqual(chooser.resumed,[]);assert.deepEqual(chooser.reopened,[selection]);
  const same=flow({execute:false,initialAddress:PRIMARY});
  same.render({address:PRIMARY,modalOpened:true});same.render({address:PRIMARY});
  assert.deepEqual(same.resumed,[]);assert.deepEqual(same.reopened,[selection]);
  const prepared=flow({prepared:true});
  prepared.render({address:PAYER,modalOpened:true});prepared.render({address:PAYER});
  assert.deepEqual(prepared.resumed,[]);assert.deepEqual(prepared.reopened,[selection]);
});

test("opening a new payer official modal requests one scoped proof without disconnect",async()=>{
  const code=compileTestSource(walletScopeCode+slice("async function openPaymentConnection(","async function performExternalPayment("));
  const order=[],scope={current:null};
  const latestPrepaymentPayer={current:{token:TOKEN,owner:OWNER,tab:"shop",
    verifiedCheckoutOwner:true,walletAddress:"",walletChain:"-239"}};
  const noop=()=>{};
  const bindings={pendingWalletScope:scope,latestPrepaymentPayer,sameTonAddress,checkoutReviewExpiresAt:{current:Date.now()+60000},rememberUnsignedShopReview:noop,
    token:TOKEN,scopedShopOwner:OWNER,activeTab:"shop",verifiedCheckoutOwner:true,walletTransportReady:true,
    paymentWalletAddress:"",deliveryWalletAddress:"",setPendingWalletConnection:noop,setLocalError:noop,setCheckout:noop,
    setWalletTxPhase:noop,isUserRejected:()=>false,stillOwner:()=>true,t:key=>key,
    deliveryWallets:[], requestShopWalletProof:async()=>{order.push("proof");return {ton_proof_payload:"synthetic"};},
    beginPaymentConnection:async (guard,payload)=>{assert.equal(guard(),true);assert.equal(payload,"synthetic");order.push("official");},
  };
  const {openPaymentConnection}=Function(...Object.keys(bindings),code+"\nreturn {openPaymentConnection};")(...Object.values(bindings));
  await Promise.all([openPaymentConnection(selection,true),openPaymentConnection(selection,true)]);
  assert.deepEqual(order,["proof","official"]);
  assert.equal(scope.current.execute,true);
});

test("an existing payer never disconnects for ordinary Shop selection",async()=>{
  const code=compileTestSource(walletScopeCode+slice("async function openPaymentConnection(","async function performExternalPayment("));
  const scope={current:null}, calls=[];
  const bindings={pendingWalletScope:scope,verifiedCheckoutOwner:true,walletTransportReady:true,paymentWalletAddress:PRIMARY,
    beginPaymentConnection:async()=>calls.push("official"),disconnectWallet:async()=>calls.push("disconnect")};
  const open=Function(...Object.keys(bindings),code+"\nreturn openPaymentConnection;")(...Object.values(bindings));
  await open(selection,true,PAYER);
  assert.deepEqual(calls,[]);
  assert.equal(scope.current,null);
});

test("selected address must match actual SDK account; fresh proof must bind before dispatch",async()=>{
  const mismatch=flow({desiredAddress:PRIMARY});
  mismatch.render({address:PAYER});
  assert.deepEqual(mismatch.resumed,[]);
  assert.deepEqual(mismatch.reopened,[selection]);
  const fresh=flow({unlinked:true});
  fresh.render({address:PAYER});
  fresh.render({address:PAYER});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(fresh.bound,[PAYER]);
  assert.deepEqual(fresh.resumed,[[selection,PAYER,""]]);
  const uncertain=flow({unlinked:true,bindFails:true});
  uncertain.render({address:PAYER});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(uncertain.bound,[PAYER]);
  assert.deepEqual(uncertain.resumed,[]);
  assert.deepEqual(uncertain.reopened,[selection]);
  const added=flow({unlinked:true,execute:false});
  added.render({address:PAYER});
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(added.bound,[PAYER]);
  assert.deepEqual(added.resumed,[],"new supplemental connection is never payment consent");
  assert.deepEqual(added.reopened,[selection]);
});

const paymentCode=compileTestSource([
  slice("function prepareSelection(", "type PaymentUiState"),
  slice("const FIXED_EFHC_PACKAGE_AMOUNTS", "function safeSessionRead("),
  slice("function itemType(", "function safeShopSku("),
  slice("function positiveFixedPoint(", "function methodLabel("),
  slice("async function performExternalPayment(", "async function refreshPaymentRecovery("),
  slice("async function executePayment(", "function deferWalletAction("),
  slice("async function payCheckout(", "// Resume only the explicit"),
].join("\n"));

async function payment({preparedMode=false,echo=PAYER,recipientOwner=OWNER,
  replaceOwner=false,replaceWallet=false,replaceDelivery=false,chain="-239",token=TOKEN,
  vip=false,deliveryWalletAddress=PRIMARY,deliveryEcho=PRIMARY,abortFails=false,explicitRejection=true,method="TON"}={}) {
  const selected=vip?{item:{sku:"EFHC_VIP_NFT_ANY",item_type:"NFT_VIP",status:"live",methods:{[method]:{price:"10.00"}}},method,vipMode:"any"}:
    {...selection,method,item:{...selection.item,methods:{[method]:{price:"10.00"}}}};
  const calls=[], noop=()=>{}, latestPrepaymentPayer={current:{owner:OWNER,token,tab:"shop",
    verifiedCheckoutOwner:Boolean(token),walletAddress:PAYER,walletChain:chain,deliveryWalletAddress}};
  const response={global_id:recipientOwner,intent_id:"1",expires_at:"2099-01-01",payer_wallet:echo,delivery_wallet:vip?deliveryEcho:null,
    tonconnect_tx:{validUntil:4102444800,network:"-239",messages:[{address:MERCHANT,amount:"10000000000"}]},
    ...(method==="USDT"?{pay_method:"USDT",amount:"10",to_wallet:MERCHANT,
      tonconnect_transport_kind:"jetton_transfer",jetton_master_address:USDT_JETTON_MASTER_ADDRESS,
      jetton_decimals:6,forward_payload_text:"EFHC2:shop_external:1:G0000000001:USDT:10000000",
      fee_message_ton_amount:"50000000",forward_ton_amount:"1"}:{})};
  const record=name=>(...args)=>{calls.push([name,...args]);};
  const bindings={
    checkout:selected,walletChooserOpen:false,payerChoice:null,checkoutReviewExpiresAt:{current:Date.now()+60000},discardUnsignedShopReview:noop,pendingWalletConnection:false,pendingWalletScope:{current:null},deferredWalletAction:{current:null},
    checkoutFlight:{current:false},paymentFlight:{current:false},readOnlyShopSession:false,paymentDenied:false,
    paymentRecoveryRequired:false,catalogLoadError:null,shopReadReady:true,verifiedCheckoutOwner:Boolean(token),
    scopedShopOwner:OWNER,token,activeTab:"shop",activeIntentId:null,activeStatus:null,resumeIntent:false,
    actionDenied:false,state:"idle",walletTransportReady:true,paymentSessionReady:true,paymentWalletAddress:PAYER,deliveryWalletAddress,signedScopeFresh:false,
    nativeShopOwnerReady:true,latestPrepaymentPayer,chosenDeliveryWallet:deliveryWalletAddress?{is_primary:deliveryWalletAddress===PRIMARY}:undefined,SHOP_PREPAYMENT_ENABLED:preparedMode,prepared:true,
    prepaymentPending:false,prepaymentFenced:false,reviewPresentForAnotherSelection:false,sameTonAddress,
    normalizeTonConnectTx,requireGenesisWalletNetwork,WalletUserRejectedError,WalletAdapterUnavailableError,
    TonConnectNotDispatchedError:class extends Error{},USDT_JETTON_MASTER_ADDRESS,t:key=>key,
    GENESIS_JSON_RPC_ENDPOINT,publicRuntimeValue:()=>undefined,requireGenesisJsonRpcEndpoint,
    buildUsdtTransferPlanFromBrowserShopIntent,buildJettonTransferTonConnectTx,
    resolveSenderJettonWallet:async args=>{calls.push(["jetton-lookup",args]);return SENDER_JETTON;},
    prepayment:{run:async (action,chosen)=>{calls.push(["prepayment",action,chosen]);
      return action==="pay"?{state:"issued",payment:response}:{state:"terminal_unpaid"};}},
    createIntent:{mutateAsync:async body=>{calls.push(["intent",body]);
      if(replaceOwner)latestPrepaymentPayer.current.owner="0000000002";
      if(replaceWallet)latestPrepaymentPayer.current.walletAddress=PRIMARY;
      if(replaceDelivery)latestPrepaymentPayer.current.deliveryWalletAddress=MERCHANT;
      return response;}},
    sendTransaction:async tx=>{calls.push(["wallet",tx]);throw new WalletUserRejectedError("tonconnect",explicitRejection);},
    abortBrowserShopIntent:async (...args)=>{calls.push(["abort",...args]);if(abortFails)throw new Error("401");},
    rememberExplicitShopRejection:record("remember-rejection"),clearExplicitShopRejection:record("clear-rejection"),setAcknowledgedAbort:noop,
    bootstrapQ:{refetch:async()=>{}},catalogQ:{refetch:async()=>{}},
    setSelectedSku:noop,rememberCheckout:noop,setLocalError:record("error"),setLocalNotice:noop,setWalletTxPhase:noop,
    setEfhcVipPurchased:noop,setConfirmedOrderId:noop,setCheckout:noop,setActiveIntentId:noop,setCreatedExpiresAt:noop,
    setReservedVipNumber:noop,isUserRejected:error=>error instanceof WalletUserRejectedError,
    linkWebAccount:record("handoff"),openPaymentConnection:record("unexpected-connect"),
    listWallets:record("unexpected-registry"),connectWallet:record("unexpected-bind"),disconnectWallet:record("unexpected-disconnect"),
    recordTonConnectReceipt:record("unexpected-signed"),
  };
  const {payCheckout}=Function(...Object.keys(bindings),paymentCode+"\nreturn {payCheckout};")(...Object.values(bindings));
  await Promise.all([payCheckout(),payCheckout()]);
  assert.equal(bindings.paymentFlight.current,false);
  assert.equal(calls.filter(([name])=>name.startsWith("unexpected-")).length,0);
  return calls;
}

test("explicit Pay with a connected unlinked payer issues a single intent and one exact-from SDK request",async()=>{
  const calls=await payment();
  const intents=calls.filter(([name])=>name==="intent");
  assert.equal(intents.length,1);
  assert.equal(intents[0][1].payer_wallet,PAYER);
  assert.equal(intents[0][1].delivery_wallet,null);
  assert.notEqual(intents[0][1].payer_wallet,PRIMARY);
  assert.equal(intents[0][1].token,TOKEN);
  const wallet=calls.filter(([name])=>name==="wallet");
  assert.equal(wallet.length,1);
  assert.equal(wallet[0][1].from,PAYER);
  assert.equal(wallet[0][1].network,"-239");
  assert.equal(wallet[0][1].messages[0].amount,"10000000000");
  assert.deepEqual(calls.filter(([name])=>name==="abort"),[["abort",TOKEN,"1","user_rejected"]]);
});


test("actual Shop USDT handler binds the same payer to the jetton lookup, encoded request and SDK from",async()=>{
  const calls=await payment({method:"USDT"});
  assert.equal(calls.filter(([name])=>name==="intent").length,1);
  const intent=calls.find(([name])=>name==="intent");
  assert.equal(intent[1].payer_wallet,PAYER);
  const lookups=calls.filter(([name])=>name==="jetton-lookup");
  assert.equal(lookups.length,1);
  assert.equal(lookups[0][1].ownerAddress,PAYER);
  assert.equal(Address.parse(lookups[0][1].jettonMasterAddress).toRawString(),
    Address.parse(USDT_JETTON_MASTER_ADDRESS).toRawString());
  const requests=calls.filter(([name])=>name==="wallet");
  assert.equal(requests.length,1);
  const tx=requests[0][1];
  assert.equal(tx.from,PAYER);
  assert.equal(tx.network,"-239");
  assert.equal(Address.parse(tx.messages[0].address).toRawString(),SENDER_JETTON);
  const body=Cell.fromBase64(tx.messages[0].payload).beginParse();
  assert.equal(body.loadUint(32),0x0f8a7ea5);
  assert.equal(body.loadUintBig(64),0n);
  assert.equal(body.loadCoins(),10000000n);
  assert.equal(body.loadAddress().toRawString(),MERCHANT);
  assert.equal(body.loadAddress().toRawString(),PAYER);
});

test("durable refusal is recorded before an abort failure, never for an ambiguous SDK error",async()=>{
  const calls=await payment({abortFails:true});
  assert.deepEqual(calls.filter(([name])=>name==="remember-rejection"),[["remember-rejection",OWNER,"1"]]);
  assert.ok(calls.findIndex(([name])=>name==="remember-rejection")<calls.findIndex(([name])=>name==="abort"));
  assert.equal(calls.filter(([name])=>name==="clear-rejection").length,0);
  assert.equal(calls.filter(([name])=>name==="wallet").length,1);
  const unknown=await payment({explicitRejection:false});
  assert.equal(unknown.filter(([name])=>name==="remember-rejection"||name==="abort").length,0);
});

test("foreign payer echo or changed wallet stops before SDK dispatch and aborts exact unpaid intent",async()=>{
  for(const scenario of [{echo:PRIMARY},{echo:null},{replaceWallet:true}]){
    const calls=await payment(scenario);
    assert.equal(calls.filter(([name])=>name==="intent").length,1);
    assert.equal(calls.filter(([name])=>name==="wallet").length,0);
    assert.deepEqual(calls.filter(([name])=>name==="abort"),[["abort",TOKEN,"1","client_not_dispatched"]]);
  }
});

test("foreign or stale owner never sends or aborts under the wrong scope; guest cannot create an intent",async()=>{
  for(const scenario of [{recipientOwner:"0000000002"},{replaceOwner:true}]){
    const calls=await payment(scenario);
    assert.equal(calls.filter(([name])=>name==="wallet"||name==="abort").length,0);
  }
  const guest=await payment({token:""});
  assert.equal(guest.filter(([name])=>name==="handoff").length,1);
  assert.equal(guest.filter(([name])=>name==="intent"||name==="wallet").length,0);
});

test("wrong TON network stops before any payable intent",async()=>{
  const calls=await payment({chain:"-3"});
  assert.equal(calls.filter(([name])=>name==="intent"||name==="wallet").length,0);
});

test("already tested dormant prepayment path still routes its issued receipt instead of duplicating the legacy intent",async()=>{
  const calls=await payment({preparedMode:true});
  assert.equal(calls.filter(([name,action])=>name==="prepayment"&&action==="pay").length,1);
  assert.equal(calls.filter(([name])=>name==="intent").length,0);
  assert.equal(calls.filter(([name])=>name==="wallet").length,1);
});

test("NFT external payer never becomes the linked delivery recipient; missing or stale delivery cannot sign",async()=>{
  const calls=await payment({vip:true});
  const intent=calls.find(([name])=>name==="intent");
  assert.equal(intent[1].payer_wallet,PAYER);
  assert.equal(intent[1].delivery_wallet,PRIMARY);
  assert.equal(calls.find(([name])=>name==="wallet")[1].from,PAYER);
  const selected=await payment({vip:true,deliveryWalletAddress:DELIVERY_OTHER,deliveryEcho:DELIVERY_OTHER});
  assert.equal(selected.find(([name])=>name==="intent")[1].delivery_wallet,DELIVERY_OTHER);
  assert.equal(selected.find(([name])=>name==="wallet")[1].from,PAYER);
  for(const scenario of [{vip:true,deliveryEcho:PAYER},{vip:true,replaceDelivery:true}]){
    const rejected=await payment(scenario);
    assert.equal(rejected.filter(([name])=>name==="wallet").length,0);
    assert.deepEqual(rejected.filter(([name])=>name==="abort"),[["abort",TOKEN,"1","client_not_dispatched"]]);
  }
  const missing=await payment({vip:true,deliveryWalletAddress:""});
  assert.equal(missing.filter(([name])=>name==="intent"||name==="wallet").length,0);
});

test("actual NFT delivery derivation accepts only the authenticated buyer’s active verified wallets",()=>{
  const code=compileTestSource(slice("const deliveryWallets =","const paymentWalletAddress ="))+
    "\nreturn {deliveryWallets,deliveryWalletAddress};";
  const wallets=[
    {wallet_address:PRIMARY,is_primary:true,is_active:true,proof_verified:true},
    {wallet_address:DELIVERY_OTHER,is_primary:false,is_active:true,proof_verified:true},
    {wallet_address:MERCHANT,is_primary:false,is_active:true,proof_verified:false},
    {wallet_address:PAYER,is_primary:false,is_active:false,proof_verified:true},
  ];
  const derive=(choice,verified=true,rows=wallets)=>Function("verifiedCheckoutOwner","profileQ","publicRecipientAddress","deliveryChoice","scopedShopOwner","sameTonAddress",code)
    (verified,{data:{wallets:rows}},address=>address,choice,OWNER,sameTonAddress);
  assert.equal(derive(null).deliveryWalletAddress,PRIMARY);
  assert.equal(derive({owner:OWNER,address:DELIVERY_OTHER}).deliveryWalletAddress,DELIVERY_OTHER);
  assert.equal(derive({owner:OWNER,address:DELIVERY_OTHER},true,wallets.filter(w=>w.wallet_address!==DELIVERY_OTHER)).deliveryWalletAddress,"","revoked selected wallet must not fallback to primary");
  assert.equal(derive({owner:OWNER,address:MERCHANT}).deliveryWalletAddress,"");
  assert.equal(derive(null,false).deliveryWalletAddress,"");
  assert.equal(derive(null).deliveryWallets.length,2);
});

test("selecting a delivery address is checkout-local and rejects non-NFT or unverified choices",()=>{
  const code=compileTestSource(slice("function chooseDeliveryWallet(","async function openWalletChooser("));
  const calls=[],wallets=[{wallet_address:PRIMARY},{wallet_address:DELIVERY_OTHER}];
  const choose=(kind,verified,address)=>{
    const bindings={checkout:{item:{item_type:kind}},itemType:item=>item.item_type,
      verifiedCheckoutOwner:verified,deliveryWallets:wallets,sameTonAddress,
      publicRecipientAddress:value=>value,scopedShopOwner:OWNER,
      setDeliveryChoice:value=>calls.push(["choice",value]),
      setWalletChooserOpen:value=>calls.push(["close",value]),setLocalError:()=>{}};
    const fn=Function(...Object.keys(bindings),code+"\nreturn chooseDeliveryWallet;")(...Object.values(bindings));
    fn(address);
  };
  choose("EFHC_PACKAGE",true,DELIVERY_OTHER);
  choose("NFT_VIP",false,DELIVERY_OTHER);
  choose("NFT_VIP",true,PAYER);
  assert.deepEqual(calls,[]);
  choose("NFT_VIP",true,DELIVERY_OTHER);
  assert.deepEqual(calls,[["choice",{owner:OWNER,address:DELIVERY_OTHER}],["close",false]]);
});

test("internal VIP purchase keeps selected linked delivery and requires matching direct receipt",async()=>{
  for(const matches of [true,false]){
    const calls=[], noop=()=>{}, chosen=DELIVERY_OTHER;
    const item={sku:"EFHC_VIP_NFT_ANY",item_type:"NFT_VIP",status:"live",methods:{EFHC:{price:"800.00000000"}}};
    const selected={item,method:"EFHC",vipMode:"any"};
    const bindings={readOnlyShopSession:false,paymentDenied:false,paymentRecoveryRequired:false,
      paymentFlight:{current:false},catalogLoadError:null,shopReadReady:true,verifiedCheckoutOwner:true,
      scopedShopOwner:OWNER,token:TOKEN,activeTab:"shop",activeIntentId:null,activeStatus:null,
      resumeIntent:false,actionDenied:false,state:"idle",deliveryWalletAddress:chosen,
      chosenDeliveryWallet:{is_primary:false},SHOP_PREPAYMENT_ENABLED:false,nativeShopOwnerReady:true,
      latestPrepaymentPayer:{current:{owner:OWNER,token:TOKEN,verifiedCheckoutOwner:true,deliveryWalletAddress:chosen}},
      sameTonAddress,t:key=>key,setSelectedSku:noop,rememberCheckout:noop,setLocalError:noop,
      setLocalNotice:message=>calls.push(["notice",message]),setWalletTxPhase:noop,setEfhcVipPurchased:noop,
      setConfirmedOrderId:noop,setReservedVipNumber:noop,setCheckout:noop,
      getStoredInternalPurchaseAttempt:()=>null,internalPurchaseAttempt:()=>"purchase-test",
      clearInternalPurchaseAttempt:()=>calls.push(["clear"]),publishShopBalanceSignal:()=>calls.push(["confirm"]),
      shopOrderIdFromUnknown:result=>result?.order_id||"",
      profileQ:{refetch:async()=>{calls.push(["recover-read"]);return {error:true};}},
      router:{push:async route=>{calls.push(["navigate",route]);}},
      purchaseEfhc:{mutateAsync:async body=>{calls.push(["purchase",body]);return {ok:true,
        order_id:"1",sku:item.sku,idempotency_key:"purchase-test",delivery_wallet:matches?chosen:PAYER};}},
    };
    const {executePayment}=Function(...Object.keys(bindings),paymentCode+"\nreturn {executePayment};")(...Object.values(bindings));
    await executePayment(selected);
    assert.equal(calls.filter(([name])=>name==="purchase").length,1);
    assert.equal(calls.find(([name])=>name==="purchase")[1].delivery_wallet,chosen);
    assert.equal(calls.filter(([name])=>name==="confirm").length,matches?1:0);
    assert.equal(calls.filter(([name])=>name==="recover-read").length,matches?0:1);
    assert.equal(calls.filter(([name])=>name==="navigate").length,matches?1:0);
  }
});

test("refresh retries only the same explicitly rejected pending intent, never dispatching payment", async()=>{
  const code=compileTestSource(slice("async function refreshPendingIntent(", "async function refreshPaymentRecovery("));
  const base={id:"1",status:"PENDING",expires_at:"2099-01-01",external_tx_hash:null};
  for (const scenario of [
    {same:true,marked:true,status:base,expectAbort:true},
    {same:true,marked:false,status:base},
    {same:true,marked:true,status:{...base,id:"2"}},
    {same:true,marked:true,status:{...base,status:"CONFIRMED"},cleared:true},
    {same:true,marked:true,status:{...base,status:"CANCELED"},cleared:true},
    {same:true,marked:true,status:{...base,external_tx_hash:"synthetic-observed"},cleared:true},
    {same:true,marked:true,status:{...base,expires_at:"2000-01-01"},cleared:true},
    {same:false,marked:true,status:base},
    {same:true,marked:true,status:base,abortFails:true,expectAbort:true}
  ]) {
    const calls=[],noop=()=>{};
    const bindings={activeIntentId:"1",scopedShopOwner:OWNER,token:TOKEN,verifiedCheckoutOwner:true,
      hasExplicitShopRejection:()=>scenario.marked,paymentFlight:{current:false},
      latestPrepaymentPayer:{current:{owner:scenario.same?OWNER:"0000000002",token:TOKEN,verifiedCheckoutOwner:true}},
      statusQ:{refetch:async()=>({data:scenario.status})},
      paymentUiState:status=>["CONFIRMED","CANCELED"].includes(status.status)?"done":"checking",
      clearExplicitShopRejection:(...args)=>calls.push(["clear",...args]),
      abortBrowserShopIntent:async(...args)=>{calls.push(["abort",...args]);if(scenario.abortFails)throw new Error("401");},
      SHOP_PREPAYMENT_ENABLED:false,setAcknowledgedAbort:noop,
      prepayment:{run:async()=>{}},setActiveIntentId:noop,setCreatedExpiresAt:noop,
      setReservedVipNumber:noop,setWalletTxPhase:noop,setLocalError:noop,
      bootstrapQ:{refetch:async()=>{}},catalogQ:{refetch:async()=>{}},
    };
    const refresh=Function(...Object.keys(bindings),code+"\nreturn refreshPendingIntent;")(...Object.values(bindings));
    await refresh();
    assert.deepEqual(calls.filter(([name])=>name==="abort"),scenario.expectAbort?[["abort",TOKEN,"1","user_rejected"]]:[]);
    assert.equal(calls.filter(([name])=>name==="clear").length,scenario.cleared||scenario.expectAbort&&!scenario.abortFails?1:0);
  }
});

test("temporarily unavailable owner verification cannot discard a live payment-only connection",()=>{
  const f=flow();
  f.render({address:PAYER,modalOpened:true});
  f.render({address:PAYER,verified:false});
  assert.equal(f.pending(),true);
  assert.deepEqual(f.resumed,[]);
  f.render({address:PAYER});
  assert.deepEqual(f.resumed,[[selection,PAYER,""]]);
});

test("unsigned review waits through a transient operation and can reopen after an old terminal status",()=>{
  const recoveredUnsignedReview={current:false}, discarded=[], restored=[];
  const draft={owner:OWNER,sku:selection.item.sku,method:"TON",expiresAt:Date.now()+60000};
  const code=compileTestSource(slice("  // A new document can recover only unsigned review","  const checkoutOpen"));
  const render=(busy,state,activeStatus)=>{
    const noop=()=>{};
    const bindings={recoveredUnsignedReview,activeTab:"shop",verifiedCheckoutOwner:true,
      catalogQ:{data:{},isFetching:false},checkout:null,pendingWalletScope:{current:null},
      deferredWalletAction:{current:null},readUnsignedShopReview:()=>draft,
      scopedShopOwner:OWNER,busy,purchaseBlocked:false,activeIntentId:activeStatus?"old":null,activeStatus,shopScopeRevision:"",
      state,resumeIntent:false,actionDenied:false,publishedCatalog:[selection.item],
      discardUnsignedShopReview:()=>discarded.push(true),isCanonicalCheckout:()=>true,methodAllowed:()=>true,
      isCustomEfhcPackage:()=>false,itemType:()=>selection.item.item_type,
      setCheckout:v=>restored.push(v),setCustomEfhcAmount:noop,setSelectedVipNumber:noop,
      setGlobalMethod:noop,setSelectedSku:noop,rememberCurrencyChoice:noop,
      documentCurrencyChoice:null,checkoutReviewExpiresAt:{current:0},useEffect:fn=>fn()};
    Function(...Object.keys(bindings),code)(...Object.values(bindings));
  };
  render(true,"checking",{status:"PENDING"});
  assert.equal(recoveredUnsignedReview.current,false);
  assert.deepEqual(discarded,[]);
  render(false,"error",{status:"EXPIRED"});
  assert.equal(restored.length,1);
  assert.equal(restored[0].item,selection.item);
  assert.deepEqual(discarded,[]);
});


test("unsigned review persists only owner, selection, distinct payer and delivery; expiry never renews",()=>{
  const stored=new Map(),key="fixture.unsigned";
  const now=Date.now(), expiresAt=now+60000;
  const {publicRecipientAddress}=runtime.load("lib/ton/publicRecipientAddress.ts");
  const bindings={
    UNSIGNED_REVIEW_KEY:key, UNSIGNED_REVIEW_TTL_MS:15*60*1000,
    safeSessionRead:k=>stored.get(k)||"",
    safeShopSku:v=>typeof v==="string"?v:"",
    validPayMethod:v=>["TON","USDT","EFHC"].includes(v)?v:null,
    itemType:item=>item.item_type,publicRecipientAddress,
    window:{sessionStorage:{setItem:(k,v)=>stored.set(k,v),removeItem:k=>stored.delete(k)}},
  };
  const code=compileTestSource(slice("function readUnsignedShopReview(","function rememberCheckout("));
  const {rememberUnsignedShopReview,readUnsignedShopReview}=Function(
    ...Object.keys(bindings),code+"\nreturn {rememberUnsignedShopReview,readUnsignedShopReview};"
  )(...Object.values(bindings));
  const vip={item:{sku:"EFHC_VIP_NFT_NUMBER_1234",item_type:"NFT_VIP_NUMBER"},
    method:"USDT",vipMode:"selected",vipNumber:"1234"};
  assert.equal(rememberUnsignedShopReview(OWNER,vip,DELIVERY_OTHER,expiresAt,PAYER),true);
  const draft=readUnsignedShopReview(OWNER);
  assert.equal(draft.expiresAt,expiresAt);
  assert.equal(draft.vipNumber,"1234");
  assert.equal(draft.method,"USDT");
  assert.ok(sameTonAddress(draft.payerAddress,PAYER));
  assert.ok(sameTonAddress(draft.deliveryAddress,DELIVERY_OTHER));
  assert.notEqual(draft.payerAddress,draft.deliveryAddress);
  assert.equal(readUnsignedShopReview("0000000002"),null);
  const raw=JSON.parse(stored.get(key));
  assert.deepEqual(Object.keys(raw).sort(),[
    "deliveryAddress","expiresAt","method","owner","payerAddress","sku","vipMode","vipNumber",
  ].sort());
  assert.equal(rememberUnsignedShopReview(OWNER,vip,DELIVERY_OTHER,now-1,PAYER),false);
  assert.equal(rememberUnsignedShopReview(OWNER,vip,DELIVERY_OTHER,now+16*60*1000,PAYER),false);
  bindings.window.sessionStorage.setItem=()=>{throw new Error("storage denied");};
  assert.equal(rememberUnsignedShopReview(OWNER,vip,DELIVERY_OTHER,expiresAt,PAYER),false);
  bindings.window.sessionStorage.setItem=(k,v)=>stored.set(k,v);
  assert.equal(rememberUnsignedShopReview(OWNER,vip,DELIVERY_OTHER,expiresAt,"invalid-wallet"),false);
  stored.set(key,JSON.stringify({...raw,expiresAt:now-1}));
  assert.equal(readUnsignedShopReview(OWNER),null);
  stored.set(key,JSON.stringify({...raw,payerAddress:"invalid-wallet"}));
  assert.equal(readUnsignedShopReview(OWNER),null);
  // No wallet selection can substitute a delivery address. The same helper
  // preserves an exact custom package review without carrying delivery data.
  const custom={item:{sku:"EFHC_PACKAGE_CUSTOM",item_type:"EFHC_PACKAGE"},
    method:"TON",customEfhcAmountD8:"250.00000000"};
  assert.equal(rememberUnsignedShopReview(OWNER,custom,"",expiresAt,PAYER),true);
  const packageDraft=readUnsignedShopReview(OWNER);
  assert.equal(packageDraft.customAmount,"250.00000000");
  assert.equal(packageDraft.deliveryAddress,undefined);
  assert.ok(sameTonAddress(packageDraft.payerAddress,PAYER));
});

test("recovered retained-payer review waits for verified owner and never dispatches payment",()=>{
  const restored=[], payers=[], recipients=[], operations=[];
  const recoveredUnsignedReview={current:false};
  const item={sku:"EFHC_VIP_NFT_NUMBER_1234",item_type:"NFT_VIP_NUMBER"};
  const draft={owner:OWNER,sku:item.sku,method:"USDT",expiresAt:Date.now()+60000,
    vipMode:"selected",vipNumber:"1234",payerAddress:PAYER,deliveryAddress:DELIVERY_OTHER,scopeRevision:"a".repeat(64)};
  const code=compileTestSource(slice("  // A new document can recover only unsigned review","  const checkoutOpen"));
  const render=(verified,activeIntentId,activeStatus,revision="a".repeat(64))=>{
    const noop=()=>{};
    const bindings={recoveredUnsignedReview,activeTab:"shop",verifiedCheckoutOwner:verified,
      catalogQ:{data:{},isFetching:false},checkout:null,pendingWalletScope:{current:null},
      deferredWalletAction:{current:null},readUnsignedShopReview:()=>draft,
      scopedShopOwner:OWNER,busy:false,purchaseBlocked:false,activeIntentId,activeStatus,shopScopeRevision:revision,
      state:activeIntentId?"pending":"idle",resumeIntent:Boolean(activeIntentId),actionDenied:false,publishedCatalog:[item],
      discardUnsignedShopReview:()=>operations.push("discard"),isCanonicalCheckout:()=>true,methodAllowed:()=>true,
      isCustomEfhcPackage:()=>false,itemType:v=>v.item_type,
      setCheckout:v=>restored.push(v),setPayerChoice:v=>payers.push(v),setDeliveryChoice:v=>recipients.push(v),
      setCustomEfhcAmount:noop,setSelectedVipNumber:noop,setGlobalMethod:noop,setSelectedSku:noop,
      rememberCurrencyChoice:noop,documentCurrencyChoice:null,checkoutReviewExpiresAt:{current:0},useEffect:fn=>fn(),
      payCheckout:()=>operations.push("pay"),performExternalPayment:()=>operations.push("dispatch"),createIntent:{mutateAsync:()=>operations.push("intent")}};
    Function(...Object.keys(bindings),code)(...Object.values(bindings));
  };
  render(false,null,null);
  render(true,null,null,"");
  render(true,"pending",{status:"PENDING"});
  assert.deepEqual(restored,[]);
  assert.deepEqual(operations,[]);
  render(true,null,null);
  assert.equal(restored.length,1);
  assert.deepEqual(payers,[{owner:OWNER,address:PAYER}]);
  assert.deepEqual(recipients,[{owner:OWNER,address:DELIVERY_OTHER}]);
  assert.deepEqual(operations,[]);
  render(true,null,null);
  assert.equal(restored.length,1);
  recoveredUnsignedReview.current=false;
  render(true,null,null,"b".repeat(64));
  assert.equal(restored.length,1,"new signed grant cannot recover prior switch review");
  assert.deepEqual(operations,["discard"]);
});

test("retained selection requires fresh signed owner, definitive payment state and a durable review before reload",async()=>{
  const code=compileTestSource(slice("async function switchRetainedCheckoutPayer(","async function payCheckout("));
  for (const mode of ["switch","active","unavailable","pending","status-unknown","owner","revoked","storage","expired","scope-changed","no-revision","disconnected","add","add-denied"]) {
    const selected={...selection,item:{...selection.item,item_type:"NFT_VIP"}};
    const operations=[];
    const latestRetainedCheckout={current:{selection:selected,owner:OWNER,token:TOKEN,tab:"shop",blocked:false}};
    const record=name=>(...args)=>operations.push([name,...args]);
    const bindings={
      scopedShopOwner:OWNER,token:TOKEN,activeTab:"shop",checkoutReviewExpiresAt:{current:Date.now()+(mode==="expired"?-1:60000)},
      latestRetainedCheckout,paymentFlight:{current:false},pendingWalletScope:{current:null},
      bootstrapQ:{refetch:async()=>{
        operations.push(["bootstrap"]);
        if(mode==="scope-changed") latestRetainedCheckout.current.token="renewed-token";
        return {data:{global_id:mode==="owner"?"0000000002":OWNER,active_payment:mode==="pending"?{id:"old"}:null}};
      }},
      profileQ:{refetch:async()=>({data:{global_id:OWNER,wallets:[{wallet_address:PAYER,is_active:true,proof_verified:mode!=="revoked"}]}})},
      activeIntentId:mode==="status-unknown"?"old":null,statusQ:{refetch:async()=>({data:{id:"old",status:"PENDING"}})},
      sameTonAddress,deliveryWalletAddress:DELIVERY_OTHER,shopScopeRevision:mode==="no-revision"?"":"a".repeat(64),
      rememberUnsignedShopReview:(...args)=>{operations.push(["checkpoint",...args]);return mode!=="storage";},
      selectRetainedWalletSession:async chosen=>{
        operations.push(["select",chosen.owner,chosen.address,chosen.stillCurrent()]);
        return mode==="active"?"active":mode==="unavailable"||mode==="disconnected"?"unavailable":"switch_reload_required";
      },
      requestShopWalletAddition:async chosen=>{
        operations.push(["add",chosen.owner,chosen.stillCurrent()]);
        return mode==="add"?"reload_required":"unavailable";
      },
      rememberCheckout:record("unsigned-url"),window:{location:{reload:record("reload")}},
      paymentWalletAddress:mode==="disconnected"?"":PRIMARY,
      latestPrepaymentPayer:{current:{walletAddress:mode==="disconnected"?"":PRIMARY}},
      openPaymentConnection:record("official-connect"),setLocalError:record("error"),t:k=>k,
    };
    const switchPayer=Function(...Object.keys(bindings),code+"\nreturn switchRetainedCheckoutPayer;")(...Object.values(bindings));
    await switchPayer(selected,mode.startsWith("add")?"":PAYER);
    const names=operations.map(operation=>operation[0]);
    if(mode==="switch"){
      assert.deepEqual(names,["bootstrap","checkpoint","select","unsigned-url","reload"]);
      assert.equal(operations[1][3],DELIVERY_OTHER,"NFT delivery is independent of retained payer");
      assert.equal(operations[1][5],PAYER);
      assert.equal(operations[1][6],"a".repeat(64));
      assert.deepEqual(operations[2],["select",OWNER,PAYER,true]);
    }else if(mode==="add"){
      assert.deepEqual(names,["bootstrap","checkpoint","add","unsigned-url","reload"]);
      assert.equal(operations[1][5],"","new slot has no guessed payer");
      assert.equal(operations[1][3],DELIVERY_OTHER);
      assert.deepEqual(operations[2],["add",OWNER,true]);
    }else{
      assert.ok(!names.includes("reload"),mode);
      if(["pending","status-unknown","owner","revoked","storage","expired","scope-changed","no-revision"].includes(mode)) assert.ok(!names.includes("select"),mode);
      if(mode==="disconnected") assert.ok(names.includes("official-connect"));
      else assert.ok(!names.includes("official-connect"),mode);
    }
  }
});

test("Shop official provider waits for both fresh signed query identities and the exact signed revision",()=>{
  assert.match(source,/bootstrapQ\.isFetchedAfterMount && profileQ\.isFetchedAfterMount/);
  assert.match(source,/bootstrapQ\.data\?\.global_id === scopedShopOwner && profileQ\.data\?\.global_id === scopedShopOwner/);
  assert.match(source,/window\.crypto\.subtle\.digest\("SHA-256", new TextEncoder\(\)\.encode\(token\)\)/);
  assert.match(source,/authorizeShopWalletScope\(\{ owner: scopedShopOwner, revision, verifiedAddresses, stillCurrent \}\)/);
  assert.match(source,/draft\.scopeRevision !== shopScopeRevision/);
});

test("explicit Add never treats wallet connection as Pay consent",async()=>{
  const code=compileTestSource(slice("async function openWalletChooser(","function chooseStoredPaymentWallet("));
  for(const mode of ["existing","empty","stale"]){
    const operations=[];
    const record=name=>(...args)=>operations.push([name,...args]);
    const bindings={
      verifiedCheckoutOwner:true,token:TOKEN,scopedShopOwner:OWNER,
      checkoutFlight:{current:false},walletTransportReady:true,paymentFlight:{current:false},
      pendingWalletScope:{current:null},checkoutReviewExpiresAt:{current:Date.now()+60000},
      latestRetainedCheckout:{current:{owner:OWNER,token:TOKEN,tab:"shop",selection,
        blocked:mode==="stale"}},activeTab:"shop",shopScopeRevision:"a".repeat(64),
      paymentWalletAddress:mode==="existing"?PRIMARY:"",
      setPayerChoice:record("choice"),switchRetainedCheckoutPayer:record("prepare-add"),
      consumeShopWalletAddition:chosen=>{operations.push(["consume-add",chosen.owner,chosen.stillCurrent()]);return true;},
      openPaymentConnection:record("official-connect"),executePayment:record("forbidden-pay"),disconnectWallet:record("forbidden-disconnect"),
    };
    const open=Function(...Object.keys(bindings),code+"\nreturn openWalletChooser;")(...Object.values(bindings));
    await open(selection);
    if(mode==="existing") assert.deepEqual(operations,[["choice",null],["prepare-add",selection,""]]);
    if(mode==="empty") assert.deepEqual(operations,[["choice",null],["consume-add",OWNER,true],["official-connect",selection,false,"","a".repeat(64)]]);
    if(mode==="stale") assert.deepEqual(operations,[]);
  }
});

test("newly verified linked payer becomes an active official session before creating a financial intent",async()=>{
  const code=compileTestSource(slice("async function confirmCurrentLinkedPayer(","async function payCheckout("));
  for(const mode of ["active","unavailable","changed"]){
    const addresses=JSON.stringify([PRIMARY,PAYER]);
    const scopeAuthority={current:{owner:OWNER,token:TOKEN,fresh:true,verifiedAddressesKey:addresses}};
    const operations=[];
    const bindings={scopedShopOwner:OWNER,token:TOKEN,checkoutReviewExpiresAt:{current:Date.now()+60000},
      scopeAuthority,verifiedAddressesKey:addresses,activeTab:"shop",shopScopeRevision:"a".repeat(64),
      latestRetainedCheckout:{current:{selection,tab:"shop",blocked:false}},latestPrepaymentPayer:{current:{walletAddress:PAYER}},
      sameTonAddress,authorizeShopWalletScope:async scope=>{operations.push(["authorize",scope.owner,scope.revision,scope.verifiedAddresses]);
        if(mode==="changed") scopeAuthority.current.token="changed";},
      selectRetainedWalletSession:async chosen=>{operations.push(["record-active",chosen.owner,chosen.address]);return mode==="active"?"active":"unavailable";},
    };
    const confirm=Function(...Object.keys(bindings),code+"\nreturn confirmCurrentLinkedPayer;")(...Object.values(bindings));
    assert.equal(await confirm(selection,PAYER),mode==="active");
    assert.deepEqual(operations[0],["authorize",OWNER,"a".repeat(64),[PRIMARY,PAYER]]);
    if(mode==="changed")assert.equal(operations.length,1);
    else assert.deepEqual(operations[1],["record-active",OWNER,PAYER]);
  }
});
