import type { DirectDepositIntent, DirectDepositContinuation } from "../lib/ton/direct-deposit-intent";
import { publicRuntimeValue } from "../lib/public-runtime";
import type { TonWalletRawTransaction } from "../lib/ton/tx";
import { createDirectDepositReview, type DirectDepositReview } from "../lib/ton/direct-deposit-review";
import React, { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { getAuthSessionRevision } from "../lib/auth-session";
import { refreshConfirmedAccountBalance } from "../queries/refreshConfirmedAccountBalance";

import { useAuthSessionController } from "../auth/AuthSessionProvider";
import { useT } from "../hooks/useT";
import { useProfileWallets } from "../queries/useProfile";
import {
  useWalletProvider,
  WalletAdapterUnavailableError,
  WalletUserRejectedError,
  type WalletTransactionPhase,
  type WalletConnectionPhase,
} from "../lib/wallet-provider";
import { TonConnectNotDispatchedError } from "../lib/tonconnect";
import { recordTonConnectReceipt } from "../lib/wallet-provider/tonConnectReceipt";
import { sameTonAddress } from "../lib/wallet-provider/primaryWalletRouting";
import { notifyDirectDepositSubmitted } from "../services/directDeposit.service";
import {
  useDirectDepositOpen,
} from "../queries/useDirectDeposit";
import { InterfaceCustomizationContext } from "./interface-settings/InterfaceCustomizationProvider";
import { Button } from "./ui/Button";
import { Modal } from "./ui/Modal";

function normalizedEfhcAmount(value: string): string | null {
  const normalized = value.trim().replace(",", ".");
  if (!/^\d+(?:\.\d{0,8})?$/.test(normalized) || !/[1-9]/.test(normalized)) return null;
  const [wholeRaw, fractionRaw = ""] = normalized.split(".");
  const whole = wholeRaw.replace(/^0+(?=\d)/, "") || "0";
  const fraction = fractionRaw.replace(/0+$/, "");
  return fraction ? `${whole}.${fraction}` : whole;
}

function depositCreditD8(value: string | null): string | null {
  if (!value) return null;
  const [whole, fraction = ""] = value.split(".");
  return `${whole}.${fraction.padEnd(8, "0")}`;
}

function validEfhcAmount(value: string): boolean {
  return normalizedEfhcAmount(value) !== null;
}

// Only show finite, non-sensitive failure codes. Wallet/private RPC error
// objects may contain URLs, tokens, addresses or signed payloads.
const DIRECT_DEPOSIT_FAILURE_CODES = new Set([
  "JETTON_WALLET_LOOKUP_UNAVAILABLE",
  "EFHC_JETTON_BALANCE_NOT_FOUND",
  "EFHC_JETTON_INSUFFICIENT_FUNDS",
  "GRAM_INSUFFICIENT_FUNDS",
  "WALLET_INSUFFICIENT_FUNDS",
  "EFHC_JETTON_MASTER_UNVERIFIED",
  "EFHC_JETTON_MASTER_MISMATCH",
  "EFHC_JETTON_WALLET_INVALID",
  "TON_MAINNET_RPC_REQUIRED",
  "TON_MAINNET_TRANSACTION_REQUIRED",
  "TON_MAINNET_WALLET_REQUIRED",
  "TONCONNECT_TRANSACTION_RESPONSE_INVALID",
  "TONCONNECT_BAD_REQUEST",
  "TONCONNECT_SESSION_UNAVAILABLE",
  "TONCONNECT_METHOD_UNSUPPORTED",
  "TONCONNECT_OUTCOME_UNKNOWN",
  "DIRECT_DEPOSIT_REVIEW_INVALID",
  "INVALID_TON_ATTACHMENT",
]);

function directDepositFailureCode(error: unknown): string | null {
  const message = error instanceof Error ? error.message : "";
  if (DIRECT_DEPOSIT_FAILURE_CODES.has(message)) return message;
  // Wallet implementations can reject before displaying their approval UI.
  // Never infer the asset from a generic insufficient-funds error.
  if (/insufficient[_\s-]*(?:funds|balance)|not enough (?:funds|balance)/i.test(message)) {
    return "WALLET_INSUFFICIENT_FUNDS";
  }
  if (/failed to fetch|networkerror|load failed/i.test(message)) {
    return "NETWORK_UNAVAILABLE";
  }
  return null;
}

type PreparedDirectDeposit = {
  tx: TonWalletRawTransaction;
  senderAddress: string;
  ownerGlobalId: string;
  amount: string;
  review: DirectDepositReview;
};

export function DepositModal(props: {
  open: boolean;
  onClose: () => void;
  walletConnectionPhase: WalletConnectionPhase;
  restoreIntent: DirectDepositIntent | null;
  continuation: DirectDepositContinuation | null;
  onCancelIntent: () => void;
  claimContinuation: (grant: DirectDepositContinuation, amount: string, address: string) => boolean;
  onRequestWallet: (mode: "binding" | "execution_fallback", amount: string) => Promise<void>;
}) {
  const t = useT();
  const authSession = useAuthSessionController();
  const queryClient = useQueryClient();
  const globalId = authSession.status === "authenticated" ? authSession.context?.global_id ?? null : null;
  const amountOwner = useRef(globalId);
  const latestOwner = useRef(globalId);
  latestOwner.current = globalId;
  const { colorThemeId } = useContext(InterfaceCustomizationContext);
  const {
    address: walletAddress,
    session: walletSession,
    restoreSettled,
    modalOpened,
    sendTransaction,
  } = useWalletProvider();
  const walletsMe = useProfileWallets(props.open);
  const [amount, setAmount] = useState("100.00000000");
  const [walletOpened, setWalletOpened] = useState(false);
  const [foreground, setForeground] = useState(false);
  const restoredIntentId = useRef<string | null>(null);
  useEffect(() => {
    const refresh = () => setForeground(document.visibilityState === "visible");
    refresh();
    document.addEventListener("visibilitychange", refresh);
    return () => document.removeEventListener("visibilitychange", refresh);
  }, []);

  const [manualStatusRequested, setManualStatusRequested] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [preparedDeposit, setPreparedDeposit] = useState<PreparedDirectDeposit | null>(null);
  const preparationRevision = useRef(0);
  const sendInProgress = useRef(false);
  const walletRequestInProgress = useRef(false);
  const [openingWallet, setOpeningWallet] = useState(false);
  const [transactionPhase, setTransactionPhase] = useState<
    WalletTransactionPhase
  >("idle");
  const [preparationFailures, setPreparationFailures] = useState(0);
  const openDeposit = useDirectDepositOpen();
  const openDepositMetadata = openDeposit.mutateAsync;

  useEffect(() => {
    if (authSession.status !== "anonymous" && (!globalId || amountOwner.current === globalId)) return;
    amountOwner.current = globalId;
    restoredIntentId.current = null;
    setAmount("100.00000000");
    setPreparedDeposit(null);
    setWalletOpened(false);
    setManualStatusRequested(false);
    setTransactionPhase("idle");
  }, [authSession.status, globalId]);
  useEffect(() => {
    const intent = props.restoreIntent;
    if (!props.open || !intent || intent.owner !== String(globalId) || restoredIntentId.current === intent.id) return;
    restoredIntentId.current = intent.id;
    preparationRevision.current += 1;
    setPreparedDeposit(null);
    setPreparing(false);
    setPreparationFailures(0);
    setAmount(intent.amount);
  }, [props.open, props.restoreIntent, globalId]);
  const amountValid = useMemo(() => validEfhcAmount(amount), [amount]);
  const creditAmount = useMemo(() => normalizedEfhcAmount(amount), [amount]);
  const creditDisplay = depositCreditD8(creditAmount);
  const connectedVerifiedWallet = useMemo(
    () => (walletsMe.data?.wallets || []).find((wallet) => (
      wallet.is_primary
      && wallet.is_active
      && wallet.proof_verified === true
      && sameTonAddress(walletAddress, wallet.wallet_address)
    )) || null,
    [walletAddress, walletsMe.data?.wallets],
  );
  const verifiedSessionReady = Boolean(walletSession && connectedVerifiedWallet);
  const walletConnectionPending = !restoreSettled || openingWallet || modalOpened
    || props.walletConnectionPhase === "restoring" || props.walletConnectionPhase === "verifying"
    || (!verifiedSessionReady && walletsMe.isFetching);
  // The button owns both connection and payment intents. Only the latter
  // requires a verified primary wallet and a fresh unsigned transaction.
  const transferActionEnabled = Boolean(props.open && globalId && amountValid
    && !preparing && !walletConnectionPending && !openDeposit.isPending
    && transactionPhase !== "signing" && !walletOpened && !manualStatusRequested);
  const transferReady = Boolean(transferActionEnabled && verifiedSessionReady
    && preparedDeposit && preparedDeposit.ownerGlobalId === String(globalId)
    && sameTonAddress(preparedDeposit.senderAddress, walletAddress)
    && preparedDeposit.amount === (creditAmount || amount)
    && preparedDeposit.tx.validUntil > Math.floor(Date.now() / 1000) + 30
    && !walletsMe.isError);

  useEffect(() => {
    if (props.open) return;
    preparationRevision.current += 1;
    setPreparing(false);
    setPreparedDeposit(null);
    setWalletOpened(false);
    setManualStatusRequested(false);
    setTransactionPhase("idle");
    setPreparationFailures(0);
    openDeposit.reset();
  }, [props.open]);

  useEffect(() => {
    // Never reuse a transaction prepared for a different connected owner.
    preparationRevision.current += 1;
    setPreparedDeposit(null);
    setPreparing(false);
    setPreparationFailures(0);
  }, [globalId, verifiedSessionReady, walletAddress]);

  const prepareDirectEfhcDeposit = useCallback(async () => {
    if (!globalId || !amountValid || !walletAddress || !verifiedSessionReady
      || walletOpened || manualStatusRequested || sendInProgress.current) {
      return;
    }
    const revision = ++preparationRevision.current;
    setPreparedDeposit(null);
    setTransactionPhase("idle");
    setPreparing(true);
    try {
      const { buildEfhcDirectDepositTx } = await import(
        "../lib/ton/efhc-deposit-transfer"
      );
      const out = await openDepositMetadata();
      const endpoint = publicRuntimeValue("NEXT_PUBLIC_TON_RPC_ENDPOINT")
        || "https://toncenter.com/api/v2/jsonRPC";
      const tx = await buildEfhcDirectDepositTx({
        endpoint,
        senderOwnerAddress: walletAddress,
        receiverOwnerAddress: out.receiver_owner_address,
        jettonMasterAddress: out.jetton_master_address,
        amountEfhc: creditAmount || amount,
        payloadText: out.forward_payload_text,
        feeMessageTonAmount: out.fee_message_ton_amount,
        forwardTonAmount: out.forward_ton_amount,
      });
      const review = createDirectDepositReview({
        tx,
        metadata: out,
        walletAddress,
        amountEfhc: creditAmount || amount,
      });
      // OWNER: the wallet alone evaluates sufficient funds. No balance RPC gate.
      if (preparationRevision.current === revision) {
        setPreparationFailures(0);
        setPreparedDeposit({
          tx,
          review,
          senderAddress: walletAddress,
          ownerGlobalId: String(globalId),
          amount: creditAmount || amount,
        });
      }
    } catch (caught) {
      if (preparationRevision.current !== revision) return;
      // Only unsigned preparation may be retried automatically.
      console.warn("EFHC_DIRECT_DEPOSIT_PREPARATION", directDepositFailureCode(caught) || "DEPOSIT_PREPARATION_FAILED");
      setPreparationFailures(count => count + 1);
      setTransactionPhase("error");
    } finally {
      if (preparationRevision.current === revision) setPreparing(false);
    }
  }, [
    amount,
    amountValid,
    creditAmount,
    globalId,
    manualStatusRequested,
    openDepositMetadata,
    verifiedSessionReady,
    walletAddress,
    walletOpened,
  ]);

  // Prepare the unsigned request after amount changes; only the owner's
  // explicit Transfer click can open TonConnect and request a signature.
  useEffect(() => {
    if (!props.open || !globalId || !amountValid || !walletAddress
      || !verifiedSessionReady || walletOpened || manualStatusRequested
      || walletConnectionPending || walletsMe.isError || preparing || preparedDeposit
      || (transactionPhase !== "idle" && transactionPhase !== "error")
      || preparationFailures >= 3 || sendInProgress.current) return;
    const timer = window.setTimeout(() => {
      void prepareDirectEfhcDeposit();
    }, [400, 2000, 5000][preparationFailures]);
    return () => window.clearTimeout(timer);
  }, [
    amountValid,
    globalId,
    manualStatusRequested,
    preparationFailures,
    walletConnectionPending,
    walletsMe.isError,
    prepareDirectEfhcDeposit,
    preparedDeposit,
    preparing,
    verifiedSessionReady,
    props.open,
    transactionPhase,
    walletAddress,
    walletOpened,
  ]);

  // A recovered network or foreground visit permits a fresh bounded
  // unsigned preparation cycle, never another wallet submission.
  useEffect(() => {
    if (!props.open || walletOpened || manualStatusRequested || preparationFailures < 3) return;
    const retry = () => {
      if (sendInProgress.current || document.visibilityState === "hidden") return;
      setPreparationFailures(0);
    };
    window.addEventListener("online", retry);
    document.addEventListener("visibilitychange", retry);
    return () => {
      window.removeEventListener("online", retry);
      document.removeEventListener("visibilitychange", retry);
    };
  }, [props.open, walletOpened, manualStatusRequested, preparationFailures]);

  // Refresh an unsigned expired payload, never retry a wallet submission.
  useEffect(() => {
    if (!props.open || !preparedDeposit || walletOpened || manualStatusRequested || transactionPhase === "signing") return;
    const millisUntilRefresh = preparedDeposit.tx.validUntil * 1000 - Date.now() - 35_000;
    const timer = window.setTimeout(() => {
      preparationRevision.current += 1;
      setPreparedDeposit(null);
      setTransactionPhase("idle");
    }, Math.max(0, millisUntilRefresh));
    return () => window.clearTimeout(timer);
  }, [preparedDeposit, props.open, transactionPhase, walletOpened, manualStatusRequested]);

  const sendPreparedDirectDeposit = useCallback((ready: PreparedDirectDeposit) => {
    // The wallet receives a fresh unsigned transaction after an explicit
    // Transfer click, or one in-memory continuation of that same click.
    // Metadata and Jetton-wallet RPC work have already completed.
    if (sendInProgress.current) return;
    const validUntil = ready.tx.validUntil;
    if (!verifiedSessionReady || !sameTonAddress(ready.senderAddress, walletAddress)
      || ready.ownerGlobalId !== String(globalId)
      || ready.amount !== (creditAmount || amount)
      || !Number.isSafeInteger(validUntil)
      || validUntil <= Math.floor(Date.now() / 1000) + 30) {
      setPreparedDeposit(null);
      setTransactionPhase("idle");
      console.warn("EFHC_DIRECT_DEPOSIT_PREPARATION", "STALE_UNSIGNED_REQUEST");
      return;
    }
    const revision = getAuthSessionRevision();
    sendInProgress.current = true;
    setTransactionPhase("signing");
    // Dispatch directly after the synchronous explicit-action/continuation guard.
    void sendTransaction(ready.tx).then(result => {
      // TonConnect may finish after leaving the original account. Never
      // apply the resulting UI state or wake-up to a different Global ID.
      if (String(latestOwner.current || "") !== ready.ownerGlobalId || revision !== getAuthSessionRevision()) return;
      recordTonConnectReceipt(ready.ownerGlobalId, "deposit", result);
      setPreparedDeposit(null);
      setTransactionPhase("signed");
      setWalletOpened(true);
      // Best-effort wake-up only after an official successful wallet response.
      void notifyDirectDepositSubmitted().then(check => {
        // "checked" completes the shared server scan, not proof this
        // particular transfer credited. Only the signed balance GET can
        // establish what is now true for this account.
        if (check.state !== "checked") return;
        return refreshConfirmedAccountBalance(queryClient, globalId, revision,
          () => latestOwner.current === globalId);
      }).catch(() => undefined);
    }).catch((caught: unknown) => {
      if (String(latestOwner.current || "") !== ready.ownerGlobalId) return;
      setPreparedDeposit(null);
      if (caught instanceof WalletUserRejectedError
          && caught.adapterId === "tonconnect" && caught.explicitRpcRejection) {
        // Exact SDK cancellation: re-prepare, require a new click.
        setPreparationFailures(0);
        setTransactionPhase("idle");
        return;
      }
      const diagnostic = directDepositFailureCode(caught) || "TONCONNECT_OUTCOME_UNKNOWN";
      console.warn("EFHC_DIRECT_DEPOSIT_SEND", diagnostic);
      // Only errors proven to precede SDK invocation may re-arm.
      // Generic message/code classification is diagnostic, not proof.
      if (caught instanceof TonConnectNotDispatchedError
          || (caught instanceof WalletAdapterUnavailableError
              && caught.adapterId === "tonconnect")) {
        setPreparationFailures(0);
        setTransactionPhase("idle");
        return;
      }
      // Any unconfirmed outcome is not proof of a failed transfer.
      // Preserve the existing dialog-level resend lock.
      setManualStatusRequested(true);
      setTransactionPhase("error");
    }).finally(() => {
      sendInProgress.current = false;
    });
  }, [amount, creditAmount, globalId, verifiedSessionReady, sendTransaction, walletAddress, queryClient]);

  async function sendDirectEfhcDeposit() {
    if (!transferActionEnabled || sendInProgress.current || walletRequestInProgress.current) return;
    // Keep the synchronous wallet gesture for a ready payment.
    if (transferReady && preparedDeposit) {
      props.onCancelIntent();
      sendPreparedDirectDeposit(preparedDeposit);
      return;
    }
    if (walletsMe.isError || !walletsMe.data) {
      // Unknown server binding is not proof that a new wallet is needed.
      await walletsMe.refetch();
      return;
    }
    if (!verifiedSessionReady) {
      walletRequestInProgress.current = true;
      setOpeningWallet(true);
      try {
        const hasVerifiedPrimary = walletsMe.data.wallets.some(wallet =>
          wallet.is_primary && wallet.is_active && wallet.proof_verified === true);
        if (creditAmount) await props.onRequestWallet(hasVerifiedPrimary ? "execution_fallback" : "binding", creditAmount);
      } finally {
        walletRequestInProgress.current = false;
        setOpeningWallet(false);
      }
      // Connection never signs a transfer. An exact fresh server bind can
      // resume this original request; the wallet still confirms the payment.
      return;
    }
    // Recover a failed or expired unsigned preparation from the same button.
    setPreparationFailures(0);
    await prepareDirectEfhcDeposit();
  }

  // Only the exact freshly server-bound continuation can dispatch once.
  // Reopened/restored drafts contain no grant and never dispatch silently.
  useEffect(() => {
    const grant = props.continuation;
    if (!grant || !foreground || !transferReady || walletsMe.isFetching || !walletsMe.isSuccess || !preparedDeposit
      || sendInProgress.current || walletRequestInProgress.current
      || !sameTonAddress(grant.address, preparedDeposit.senderAddress)
      || grant.intent.amount !== preparedDeposit.amount || grant.intent.owner !== preparedDeposit.ownerGlobalId) return;
    if (props.claimContinuation(grant, preparedDeposit.amount, preparedDeposit.senderAddress)) {
      sendPreparedDirectDeposit(preparedDeposit);
    }
  }, [props.continuation, props.claimContinuation, foreground, transferReady, walletsMe.isFetching, walletsMe.isSuccess, preparedDeposit, sendPreparedDirectDeposit]);


  return (
    <Modal
      open={props.open && (amountOwner.current === globalId || amountOwner.current === null)}
      onClose={props.onClose}
      closeDisabled={openingWallet || preparing || openDeposit.isPending || transactionPhase === "signing"}
      title={t("deposit.direct_title")}
      referenceLayout="deposit"
      portalColorThemeId={colorThemeId}
    >
      <div
        className="efhc-direct-deposit efhc-reference-deposit-form"
        data-direct-deposit-runtime="efhc-jetton-wallet-reconciliation"
        data-direct-deposit-kind="efhc-jetton-to-efhcm"
        data-direct-deposit-label="direct"
        data-direct-deposit-entry="wallet-provider"
      >
        <>
            <label className="efhc-direct-deposit_exchange-title">
              <span>{t("deposit.amount_label")}</span>
              <div className="efhc-direct-deposit_amount-control">
                <input
                  type="text"
                  inputMode="decimal"
                  autoComplete="off"
                  value={amount}
                  disabled={transactionPhase === "signing" || manualStatusRequested || walletOpened}
                  data-direct-deposit-amount="efhc-jetton"
                  placeholder={t("deposit.amount_placeholder")}
                  aria-invalid={!amountValid}
                  onChange={(event) => {
                    props.onCancelIntent();
                    preparationRevision.current += 1;
                    setPreparedDeposit(null);
                    setPreparing(false);
                    setTransactionPhase("idle");
                    setAmount(event.target.value);
                    setPreparationFailures(0);
                  }}
                />
              </div>
            </label>
            <div className="efhc-direct-deposit_summary efhc-reference-deposit-summary" data-direct-deposit-summary="exchange-like">
              <div>
                <small>{t("exchange.receive_label")}:</small>
                <strong data-direct-deposit-credit-preview="true">
                  {creditDisplay ? `${creditDisplay} EFHCm` : "—"}
                </strong>
              </div>
            </div>
        </>

        <div className="efhc-direct-deposit_actions source-row">
          <Button
              variant="primary"
              disabled={!transferActionEnabled}
              className="source-button"
              data-direct-deposit-action="send-efhc-jetton"
              onClick={() => void sendDirectEfhcDeposit()}
            >
              {t("deposit.direct_send_efhc")}
          </Button>
          <Button variant="secondary" className="source-button secondary" data-direct-deposit-action="cancel" onClick={props.onClose} disabled={openingWallet || preparing || openDeposit.isPending || transactionPhase === "signing"}>
            {t("common.cancel")}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

/* Direct deposit = EFHC jetton -> EFHCm only. */
