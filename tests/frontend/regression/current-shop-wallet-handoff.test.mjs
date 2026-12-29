import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { sourceRuntime } from "../helpers/source-runtime.mjs";

const source = readFileSync(new URL("../../../frontend/src/features/browser-shop/BrowserShopPage.tsx", import.meta.url), "utf8");
const { sameTonAddress } = sourceRuntime().load("lib/wallet-provider/primaryWalletRouting.ts");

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
  return { render, selection, pending: () => pending, resumed, reopened, error: () => error, phase: () => phase, scope: pendingPrimaryScope };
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
