import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { compileTestSource } from "../helpers/test-compiler.mjs";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const source = readFileSync(new URL("../../../frontend/src/features/browser-shop/BrowserShopPage.tsx", import.meta.url), "utf8");
const runtime = sourceRuntime();
const { sameTonAddress, routePrimaryWalletExecution } = runtime.load("lib/wallet-provider/primaryWalletRouting.ts");
const { normalizeTonConnectTx } = runtime.load("lib/ton/tonconnect-normalize.ts");
const { WalletUserRejectedError, WalletAdapterUnavailableError } = runtime.load("lib/wallet-provider/types.ts");

// Run the two actual React effects with their closure values and state setters.
// No wallet is contacted; only official SDK event order is supplied as input.
function effect(marker, bindings) {
  const bodyStart = source.indexOf(marker);
  assert.ok(bodyStart >= 0, "missing production effect");
  const end = source.indexOf("\n  }, [", bodyStart);
  assert.ok(end > bodyStart, "incomplete production effect");
  return Function(...Object.keys(bindings), source.slice(bodyStart, end))(...Object.values(bindings));
}
const PRIMARY = "0:" + "1".repeat(64);
const OTHER = "0:" + "2".repeat(64);
function flow({ prepared = false, execute = true } = {}) {
  const selection = { sku: "EFHC_100", method: "TON" };
  let pending = selection, sawDisconnect = true, initial = "", error = "", phase = "";
  const pendingPrimaryScope = { current: { token: "shop", owner: "0000000001", tab: "shop", execute, primaryAddress: PRIMARY } };
  let resumed = [], reopened = [];
  function render({ address = "", ready = true, modalOpened = false, token = "shop", owner = "0000000001", tab = "shop" } = {}) {
    const selectedPaymentWallet = { wallet_address: PRIMARY };
    const walletTransportReady = ready && !modalOpened;
    const primaryPaymentSessionReady = walletTransportReady && sameTonAddress(address, PRIMARY);
    const bindings = () => ({
      pendingPrimaryPayment: pending,
      primaryPaymentSessionReady, walletTransportReady, walletAddress: address,
      selectedPaymentWallet, pendingSawDisconnect: sawDisconnect, pendingInitialSessionAddress: initial,
      pendingPrimaryScope, token, scopedShopOwner: owner, activeTab: tab, verifiedCheckoutOwner: true,
      SHOP_PREPAYMENT_ENABLED: prepared, sameTonAddress,
      t: key => key, setPendingPrimaryPayment: next => { pending = next; },
      setPendingInitialSessionAddress: next => { initial = next; },
      setPendingSawDisconnect: next => { sawDisconnect = next; },
      setWalletTxPhase: next => { phase = next; }, setLocalError: next => { error = next; },
      setCheckout: next => { reopened.push(next); }, executePayment: async next => { resumed.push(next); },
    });
    effect("if (!pendingPrimaryPayment || !primaryPaymentSessionReady) return;", bindings());
    effect("if (!pendingPrimaryPayment || primaryPaymentSessionReady) return;", bindings());
  }
  function connectionEnd(end, actualAddress) {
    const marker = "useEffect(() => subscribeTonConnectConnectionEnd(";
    const start = source.indexOf(marker) + marker.length;
    const stop = source.indexOf("\n  }), [", start);
    assert.ok(start >= marker.length && stop > start);
    let listener;
    const bindings = {
      subscribeTonConnectConnectionEnd: fn => { listener = fn; },
      pendingPrimaryPayment: pending, tonConnectBindingRequested: false, pendingPrimaryScope,
      token: "shop", scopedShopOwner: "0000000001", activeTab: "shop", verifiedCheckoutOwner: true,
      latestPrepaymentPayer: { current: { walletAddress: actualAddress } }, sameTonAddress,
      setCheckout: next => { reopened.push(next); }, setPendingPrimaryPayment: next => { pending = next; },
      setTonConnectBindingRequested: () => {}, setTonConnectProofState: () => {},
      setPendingInitialSessionAddress: next => { initial = next; }, setPendingSawDisconnect: next => { sawDisconnect = next; },
      shopBindingAttemptRef: { current: "" }, setWalletTxPhase: next => { phase = next; },
      setLocalError: next => { error = next; }, t: key => key,
    };
    Function(...Object.keys(bindings), "subscribeTonConnectConnectionEnd(" + source.slice(start, stop) + "})")(...Object.values(bindings));
    listener(end, actualAddress);
  }
  return { render, connectionEnd, selection, pending: () => pending, resumed, reopened, error: () => error, phase: () => phase, scope: pendingPrimaryScope };
}

test("a matching wallet arriving while the official modal closes preserves and resumes exactly one Shop payment", () => {
  const f = flow();
  f.render({ address: PRIMARY, modalOpened: true });
  assert.equal(f.pending(), f.selection, "connection is not a mismatch while the official modal is still open");
  assert.equal(f.error(), "");
  assert.deepEqual(f.resumed, []);
  f.render({ address: PRIMARY });
  assert.equal(f.pending(), null);
  assert.deepEqual(f.resumed, [f.selection]);
  f.render({ address: PRIMARY });
  assert.deepEqual(f.resumed, [f.selection]);
});

test("wrong wallet, changed owner, and prepared checkout never dispatch a payment", () => {
  const wrong = flow();
  wrong.render({ address: OTHER, modalOpened: true });
  assert.equal(wrong.pending(), wrong.selection);
  wrong.render({ address: OTHER });
  assert.equal(wrong.pending(), null);
  assert.equal(wrong.error(), "wallet.primary_mismatch");
  assert.deepEqual(wrong.resumed, []);
  const dismissed = flow();
  dismissed.scope.current = null;
  dismissed.render({ address: PRIMARY });
  assert.equal(dismissed.pending(), null);
  assert.deepEqual(dismissed.resumed, []);
  const changed = flow();
  changed.render({ address: PRIMARY, owner: "0000000002" });
  assert.equal(changed.pending(), null);
  assert.deepEqual(changed.resumed, []);
  const prepared = flow({ prepared: true });
  prepared.render({ address: PRIMARY, modalOpened: true });
  assert.equal(prepared.pending(), prepared.selection);
  prepared.render({ address: PRIMARY });
  assert.deepEqual(prepared.resumed, []);
  assert.deepEqual(prepared.reopened, [prepared.selection]);
  const chooser = flow({ execute: false });
  chooser.render({ address: PRIMARY });
  assert.deepEqual(chooser.resumed, [], "changing a wallet is not payment consent");
  assert.deepEqual(chooser.reopened, [chooser.selection]);
});

test("a fallback connection replaces the old transport before opening the official chooser", async () => {
  const start = source.indexOf("async function openTonConnectExecutionChooser(");
  const bodyStart = source.indexOf(") {", start) + 3;
  const end = source.indexOf("\n  }\n", bodyStart);
  assert.ok(start >= 0 && end > bodyStart);
  const order = [];
  const bindings = {
    reason: "primary_transport_unavailable", walletAddress: OTHER, selectedPaymentWallet: { wallet_address: PRIMARY },
    walletTransportReady: true, verifiedCheckoutOwner: true, nativeShopOwnerReady: true,
    token: "shop", scopedShopOwner: "0000000001", activeTab: "shop", pendingPrimaryScope: { current: null },
    latestPrepaymentPayer: { current: { token: "shop", owner: "0000000001", verifiedCheckoutOwner: true, walletAddress: OTHER } },
    t: key => key, setLocalError: () => {}, setPendingPrimaryPayment: () => {}, setTonConnectBindingRequested: () => {},
    setTonConnectProofState: () => {}, setWalletTxPhase: () => {}, setCheckout: () => {}, isUserRejected: () => false, sameTonAddress,
    disconnectWallet: async () => { order.push("disconnect"); },
    connectWallet: async () => { order.push("connect"); },
    prepareProof: async () => { throw new Error("existing binding does not need a new proof"); },
  };
  await Function(...Object.keys(bindings), "return (async () => {" + source.slice(bodyStart, end) + "})();")(...Object.values(bindings));
  assert.deepEqual(order, ["disconnect", "connect"]);
});

test("explicit Shop pay with the restored primary reaches exactly one unsigned SDK request", async () => {
  const slice = (from, until) => {
    const start = source.indexOf(from), end = source.indexOf(until, start);
    assert.ok(start >= 0 && end > start);
    return source.slice(start, end);
  };
  // Compile the actual production checkout, routing and handoff handlers, not a
  // duplicate payment implementation. Both server and wallet are test boundaries.
  const code = [
    slice("function prepareSelection(", "type PaymentUiState"),
    slice("const FIXED_EFHC_PACKAGE_AMOUNTS", "function safeSessionRead("),
    slice("function itemType(", "function safeShopSku("),
    slice("function positiveFixedPoint(", "function methodLabel("),
    slice("async function performExternalPayment(", "async function refreshPaymentRecovery("),
    slice("async function executePayment(", "function deferWalletAction("),
    slice("async function payCheckout(", "// Resume only the explicit"),
  ].join("\n");
  const compiled = compileTestSource(code);
  for (const preparedMode of [false, true]) {
    const calls = [], owner = "0000000001", token = "scoped-test-only";
    const selected = { item: { sku: "EFHC_PACKAGE_100", item_type: "EFHC_PACKAGE", status: "live",
      methods: { TON: { price: "10.00" } } }, method: "TON" };
    const primary = { wallet_address: PRIMARY, wallet_app: "tonkeeper", is_primary: true, is_active: true, proof_verified: true };
    const syntheticIntent = { global_id: owner, intent_id: "1", expires_at: "2099-01-01",
      tonconnect_tx: { validUntil: 4102444800, network: "-239", messages: [{ address: OTHER, amount: "10000000000" }] } };
    const record = name => (...args) => { calls.push([name, ...args]); };
    const noop = () => {};
    const bindings = {
      checkout: selected, pendingPrimaryPayment: null, pendingPrimaryScope: { current: null }, deferredWalletAction: { current: null },
      checkoutFlight: { current: false }, paymentFlight: { current: false },
      readOnlyShopSession: false, paymentDenied: false, paymentRecoveryRequired: false, catalogLoadError: null,
      shopReadReady: true, verifiedCheckoutOwner: true, scopedShopOwner: owner, token, activeTab: "shop",
      activeIntentId: null, activeStatus: null, resumeIntent: false, actionDenied: false, state: "idle",
      walletSyncRequired: false, walletTransportReady: true, nativeShopOwnerReady: true,
      walletAddress: PRIMARY, walletSession: { address: PRIMARY }, selectedPaymentWallet: primary,
      linkedWalletChoices: [primary], latestPrepaymentPayer: { current: { owner, token, verifiedCheckoutOwner: true, walletAddress: PRIMARY } },
      SHOP_PREPAYMENT_ENABLED: preparedMode, prepared: true, prepaymentPending: false, prepaymentFenced: false,
      reviewPresentForAnotherSelection: false, sameTonAddress, routePrimaryWalletExecution, normalizeTonConnectTx,
      WalletUserRejectedError, WalletAdapterUnavailableError, TonConnectNotDispatchedError: class extends Error {},
      USDT_JETTON_MASTER_ADDRESS: "unused", t: key => key,
      prepayment: { run: async (action, selection) => {
        calls.push(["prepayment", action, selection]);
        return action === "pay" ? { state: "issued", payment: syntheticIntent } : { state: "terminal_unpaid" };
      } },
      createIntent: { mutateAsync: async body => { calls.push(["intent", body]); return syntheticIntent; } },
      sendTransaction: async tx => {
        calls.push(["wallet", tx]);
        // Only an explicitly refused fake transport call; there is no signed BOC.
        throw new WalletUserRejectedError("tonconnect", true);
      },
      abortBrowserShopIntent: async (...args) => { calls.push(["abort", ...args]); },
      bootstrapQ: { refetch: async () => {} }, catalogQ: { refetch: async () => {} },
      setSelectedSku: noop, rememberCheckout: noop, setLocalError: noop, setLocalNotice: noop,
      setWalletTxPhase: noop, setEfhcVipPurchased: noop, setConfirmedOrderId: noop,
      setPendingPrimaryPayment: noop, setCheckout: noop, setActiveIntentId: noop, setCreatedExpiresAt: noop, setReservedVipNumber: noop,
      isUserRejected: error => error instanceof WalletUserRejectedError,
      listWallets: record("unexpected-registry"), connectWallet: record("unexpected-connect"),
      disconnectWallet: record("unexpected-disconnect"), recordTonConnectReceipt: record("unexpected-signed"),
    };
    const { payCheckout } = Function(...Object.keys(bindings), compiled + "\nreturn { payCheckout };")(...Object.values(bindings));
    await Promise.all([payCheckout(), payCheckout()]); // a double tap must not create a second payable intent.
    const payments = calls.filter(([name, action]) => name === "intent" || (name === "prepayment" && action === "pay"));
    assert.equal(payments.length, 1);
    assert.equal(payments[0][0], preparedMode ? "prepayment" : "intent");
    const walletRequests = calls.filter(([name]) => name === "wallet");
    assert.equal(walletRequests.length, 1);
    assert.equal(walletRequests[0][1].network, "-239");
    assert.equal(walletRequests[0][1].messages[0].amount, "10000000000");
    assert.deepEqual(calls.filter(([name]) => name === "abort"), [["abort", token, "1", "user_rejected"]]);
    assert.equal(calls.filter(([name]) => name.startsWith("unexpected-")).length, 0);
    assert.equal(bindings.paymentFlight.current, false);
  }
});

test("official cancellation observation cannot erase a confirmed matching Shop wallet before payment continuation", () => {
  const f = flow();
  f.render({address: PRIMARY, modalOpened: true});
  f.connectionEnd("cancelled", PRIMARY);
  assert.equal(f.pending(), f.selection);
  f.render({address: PRIMARY});
  f.render({address: PRIMARY});
  assert.deepEqual(f.resumed, [f.selection]);
  const cancelled = flow();
  cancelled.connectionEnd("cancelled", "");
  cancelled.render({address: PRIMARY});
  assert.equal(cancelled.pending(), null);
  assert.deepEqual(cancelled.resumed, []);
  const failed = flow();
  failed.connectionEnd("failed", PRIMARY);
  failed.render({address: PRIMARY});
  assert.deepEqual(failed.resumed, []);
  const wrong = flow();
  wrong.connectionEnd("cancelled", OTHER);
  wrong.render({address: OTHER});
  assert.deepEqual(wrong.resumed, []);
});

test("a scoped Shop query identity remains independent from browser-native guest replacement", () => {
  const querySource = readFileSync(new URL("../../../frontend/src/queries/useBrowserShop.ts", import.meta.url), "utf8");
  let nativeOwner = "guest-a", revision = 1;
  const keys = token => ["useBrowserShopBootstrap", "useBrowserShopProfile"].map(name => {
    const start = querySource.indexOf("export function " + name), stop = querySource.indexOf("\n}\n", start);
    assert.ok(start >= 0 && stop > start);
    const queryCode = compileTestSource(querySource.slice(start, stop + 2).replace("export function ", "function "));
    return Function("useQuery", "queryKeys", "useAuthOwnerGlobalId", "getAuthSessionRevision", "pageEntryOptions", "token", "getBrowserShopBootstrap", "getBrowserShopProfile",
      queryCode + "\nreturn " + name + "(token).queryKey;")(x => x,
      { browserShop: {bootstrap: t => ["browser-shop", "bootstrap", t], profile: t => ["browser-shop", "profile", t]} },
      () => nativeOwner, () => revision, () => ({}), token, () => {}, () => {});
  });
  const before = keys("verified-scope-a");
  nativeOwner = "guest-b"; revision++;
  assert.deepEqual(keys("verified-scope-a"), before);
  assert.notDeepEqual(keys("verified-scope-b"), before);
});
