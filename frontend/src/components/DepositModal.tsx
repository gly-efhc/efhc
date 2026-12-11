import { publicRuntimeValue } from "../lib/public-runtime";
import type { TonWalletRawTransaction } from "../lib/ton/tx";
import { createDirectDepositReview, type DirectDepositReview } from "../lib/ton/direct-deposit-review";
import React, { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useAuthSessionController } from "../auth/AuthSessionProvider";
import { useT } from "../hooks/useT";
import { useWalletsMe } from "../hooks/useWalletsMe";
import {
  useWalletProvider,
  type WalletTransactionPhase,
  type WalletConnectionPhase,
} from "../lib/wallet-provider";
import { primaryLinkedWallet, sameTonAddress } from "../lib/wallet-provider/primaryWalletRouting";
import { queryKeys } from "../queries/queryKeys";
import { runSharedDepositCheck } from "../services/directDeposit.service";
import {
  useDirectDepositOpen,
  useDirectDepositStatus,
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
  onConnectWallet: () => Promise<void>;
  onResumeWallet: (expectedAddress: string) => Promise<void>;
  walletConnectionPhase: WalletConnectionPhase;
}) {
  const t = useT();
  const authSession = useAuthSessionController();
  const globalId = authSession.status === "authenticated" ? authSession.context?.global_id ?? null : null;
  const queryClient = useQueryClient();
  const { colorThemeId } = useContext(InterfaceCustomizationContext);
  const {
    address: walletAddress,
    session: walletSession,
    restoreSettled,
    modalOpened,
    sendTransaction,
    isUserRejected,
  } = useWalletProvider();
  const walletsMe = useWalletsMe();
  const [amount, setAmount] = useState("100.00000000");
  const [openedAt, setOpenedAt] = useState<string | null>(null);
  const [walletOpened, setWalletOpened] = useState(false);
  const [checkingOnChain, setCheckingOnChain] = useState(false);
  const [manualStatusRequested, setManualStatusRequested] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [openingWallet, setOpeningWallet] = useState(false);
  const [expectedResumeAddress, setExpectedResumeAddress] = useState<string | null>(null);
  const walletConnectInProgress = useRef(false);
  const [preparedDeposit, setPreparedDeposit] = useState<PreparedDirectDeposit | null>(null);
  const preparationRevision = useRef(0);
  const sendInProgress = useRef(false);
  const [transactionPhase, setTransactionPhase] = useState<
    WalletTransactionPhase
  >("idle");
  const [error, setError] = useState<string | null>(null);
  const [errorSource, setErrorSource] = useState<"transfer" | "check">("transfer");
  const openDeposit = useDirectDepositOpen();
  const openDepositMetadata = openDeposit.mutateAsync;
  const statusQ = useDirectDepositStatus(openedAt);

  const amountValid = useMemo(() => validEfhcAmount(amount), [amount]);
  const creditAmount = useMemo(() => normalizedEfhcAmount(amount), [amount]);
  const creditDisplay = depositCreditD8(creditAmount);
  const connectedVerifiedWallet = useMemo(
    () => (walletsMe.data?.wallets || []).find((wallet) => (
      wallet.is_active
      && wallet.proof_verified === true
      && sameTonAddress(walletAddress, wallet.wallet_address)
    )) || null,
    [walletAddress, walletsMe.data?.wallets],
  );
  const primary = primaryLinkedWallet(walletsMe.data?.wallets);
  const linkedPrimaryAddress = primary?.proof_verified === true ? primary.wallet_address : null;
  const verifiedSessionReady = Boolean(connectedVerifiedWallet
    && (!expectedResumeAddress || sameTonAddress(walletAddress, expectedResumeAddress)));
  const walletConnectionPending = !restoreSettled || openingWallet || modalOpened
    || props.walletConnectionPhase === "verifying"
    || (!walletsMe.data && walletsMe.isFetching);
  const transferReady = Boolean(props.open && globalId && amountValid && verifiedSessionReady
    && preparedDeposit && preparedDeposit.ownerGlobalId === String(globalId)
    && sameTonAddress(preparedDeposit.senderAddress, walletAddress)
    && preparedDeposit.amount === (creditAmount || amount)
    && preparedDeposit.tx.validUntil > Math.floor(Date.now() / 1000) + 30
    && !preparing && !walletConnectionPending && !openDeposit.isPending
    && !walletsMe.isError && transactionPhase !== "signing" && !walletOpened && !manualStatusRequested);
  const confirmed = statusQ.data?.state === "confirmed";

  // Notification visibility is independent of transaction and wallet state.
  const notice = transactionPhase === "rejected"
    ? { kind: "rejected", title: t("wallet.transaction_rejected"), detail: "" }
    : confirmed
      ? { kind: "confirmed", title: t("deposit.status_confirmed_title")
          + (statusQ.data?.amount_efhc ? ` · ${statusQ.data.amount_efhc} EFHCm` : ""), detail: "" }
      : error
        ? { kind: "error", title: errorSource === "check" ? t("common.data_unavailable") : t("deposit.direct_error_title"), detail: error }
        : !walletOpened && !verifiedSessionReady && restoreSettled && walletSession && !walletConnectionPending
          ? { kind: "error", title: t("wallet.connection_title"),
              detail: t(expectedResumeAddress ? "wallet.primary_mismatch" : "wallet.restore_requires_proof") }
          : null;
  const noticeKey = notice ? JSON.stringify([notice.kind, notice.title, notice.detail]) : null;
  const [dismissedNotice, setDismissedNotice] = useState<string | null>(null);
  useEffect(() => {
    setDismissedNotice(null);
    if (!props.open || !noticeKey) return;
    const timer = window.setTimeout(() => setDismissedNotice(noticeKey), 10_000);
    return () => window.clearTimeout(timer);
  }, [props.open, noticeKey]);
  const showNotice = Boolean(notice && noticeKey !== dismissedNotice);


  useEffect(() => {
    if (!confirmed) return;
    void Promise.all([
      queryClient.invalidateQueries({
        queryKey: queryKeys.snapshot.current(globalId),
      }),
      queryClient.invalidateQueries({
        queryKey: queryKeys.profile.balanceHistory(globalId),
      }),
    ]);
  }, [confirmed, globalId, queryClient]);

  useEffect(() => {
    if (props.open) return;
    preparationRevision.current += 1;
    setPreparing(false);
    setPreparedDeposit(null);
    setOpenedAt(null);
    setExpectedResumeAddress(null);
    setWalletOpened(false);
    setCheckingOnChain(false);
    setManualStatusRequested(false);
    setTransactionPhase("idle");
    setError(null);
    setErrorSource("transfer");
    openDeposit.reset();
  }, [props.open]);

  useEffect(() => {
    // Never reuse a transaction prepared for a different connected owner.
    preparationRevision.current += 1;
    setPreparedDeposit(null);
    setPreparing(false);
  }, [globalId, verifiedSessionReady, walletAddress]);

  const prepareDirectEfhcDeposit = useCallback(async () => {
    if (!globalId || !amountValid || !walletAddress || !verifiedSessionReady) {
      return;
    }
    const revision = ++preparationRevision.current;
    setError(null);
    setErrorSource("transfer");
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
      if (isUserRejected(caught)) {
        setTransactionPhase("rejected");
        setError(t("wallet.transaction_rejected"));
        return;
      }
      setTransactionPhase("error");
      const diagnostic = directDepositFailureCode(caught);
      setError(diagnostic
        ? `${t("common.data_unavailable")} (${diagnostic})`
        : `${t("common.data_unavailable")} (DEPOSIT_PREPARATION_FAILED)`);
    } finally {
      if (preparationRevision.current === revision) setPreparing(false);
    }
  }, [
    amount,
    amountValid,
    creditAmount,
    globalId,
    isUserRejected,
    openDepositMetadata,
    verifiedSessionReady,
    t,
    walletAddress,
  ]);

  // Prepare the unsigned request after amount changes; only the owner's
  // explicit Transfer click can open TonConnect and request a signature.
  useEffect(() => {
    if (!props.open || !globalId || !amountValid || !walletAddress
      || !verifiedSessionReady || walletOpened || preparing || preparedDeposit
      || transactionPhase !== "idle") return;
    const timer = window.setTimeout(() => {
      void prepareDirectEfhcDeposit();
    }, 400);
    return () => window.clearTimeout(timer);
  }, [
    amountValid,
    globalId,
    prepareDirectEfhcDeposit,
    preparedDeposit,
    preparing,
    verifiedSessionReady,
    props.open,
    transactionPhase,
    walletAddress,
    walletOpened,
  ]);

  // Refresh an unsigned expired payload, never retry a wallet submission.
  useEffect(() => {
    if (!props.open || !preparedDeposit || walletOpened || transactionPhase === "signing") return;
    const millisUntilRefresh = preparedDeposit.tx.validUntil * 1000 - Date.now() - 35_000;
    const timer = window.setTimeout(() => {
      preparationRevision.current += 1;
      setPreparedDeposit(null);
      setTransactionPhase("idle");
    }, Math.max(0, millisUntilRefresh));
    return () => window.clearTimeout(timer);
  }, [preparedDeposit, props.open, transactionPhase, walletOpened]);

  const sendPreparedDirectDeposit = useCallback((ready: PreparedDirectDeposit) => {
    // The wallet must receive sendTransaction directly in the user click
    // gesture. Metadata and Jetton-wallet RPC work have already completed.
    if (sendInProgress.current) return;
    const validUntil = ready.tx.validUntil;
    if (!verifiedSessionReady || !sameTonAddress(ready.senderAddress, walletAddress)
      || ready.ownerGlobalId !== String(globalId)
      || ready.amount !== (creditAmount || amount)
      || !Number.isSafeInteger(validUntil)
      || validUntil <= Math.floor(Date.now() / 1000) + 30) {
      setPreparedDeposit(null);
      setError(t("deposit.direct_open_failed"));
      return;
    }
    sendInProgress.current = true;
    setError(null);
    setTransactionPhase("signing");
    const startedAt = new Date().toISOString();
    // This call must occur before the first await following the click.
    void sendTransaction(ready.tx).then(() => {
      setPreparedDeposit(null);
      setTransactionPhase("signed");
      setOpenedAt(startedAt);
      setWalletOpened(true);
    }).catch((caught: unknown) => {
      setPreparedDeposit(null);
      if (isUserRejected(caught)) {
        setTransactionPhase("rejected");
        setError(t("wallet.transaction_rejected"));
        return;
      }
      setTransactionPhase("error");
      const diagnostic = directDepositFailureCode(caught) || "TONCONNECT_OUTCOME_UNKNOWN";
      // Wallet owns the insufficient-funds UX. Never duplicate it in EFHC.
      // A rejection is not a signature or settlement; retry requires a new click.
      if (diagnostic === "WALLET_INSUFFICIENT_FUNDS"
        || diagnostic === "EFHC_JETTON_INSUFFICIENT_FUNDS"
        || diagnostic === "GRAM_INSUFFICIENT_FUNDS") {
        setError(null);
        return;
      }
      // A missing/ambiguous wallet response is not proof of a failed transfer.
      // Keep the existing on-chain verification flow available, with no resend.
      if (diagnostic === "TONCONNECT_OUTCOME_UNKNOWN"
        || diagnostic === "TONCONNECT_TRANSACTION_RESPONSE_INVALID") {
        setOpenedAt(startedAt);
        setManualStatusRequested(true);
        setErrorSource("check");
        setError(`${t("common.data_unavailable")} (${diagnostic})`);
        return;
      }
      setError(`${t("wallet.transaction_failed")} (${diagnostic})`);
    }).finally(() => {
      sendInProgress.current = false;
    });
  }, [amount, creditAmount, globalId, isUserRejected, verifiedSessionReady, sendTransaction, t, walletAddress]);

  async function checkDepositOnChain() {
    if (!globalId || checkingOnChain) return;
    setCheckingOnChain(true);
    setError(null);
    setErrorSource("check");
    // No wallet signing or payment is involved in the verification request.
    // Initial check also covers already-transferred deposits when the modal
    // is reopened; a new transfer remains scoped to its own signed-at time.
    if (!openedAt) {
      setManualStatusRequested(true);
      setOpenedAt(new Date(Date.now() - 7 * 24 * 3600 * 1000).toISOString());
    }
    try {
      await runSharedDepositCheck();
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: queryKeys.snapshot.current(globalId),
        }),
        queryClient.invalidateQueries({
          queryKey: queryKeys.profile.balanceHistory(globalId),
        }),
      ]);
      if (openedAt) await statusQ.refetch();
    } catch {
      setError(t("common.load_error") + " (DIRECT_DEPOSIT_CHECK_UNAVAILABLE)");
    } finally {
      setCheckingOnChain(false);
    }
  }

  async function sendDirectEfhcDeposit() {
    setErrorSource("transfer");
    if (!transferReady || !preparedDeposit || sendInProgress.current) return;
    sendPreparedDirectDeposit(preparedDeposit);
  }

  async function restoreDepositWallet() {
    if (!globalId || preparing || sendInProgress.current || verifiedSessionReady) return;
    setErrorSource("transfer");
    setError(null);
    // Keep the amount and deposit flow intact. Reuse the single official
    // wallet chooser with the same verified binding path as the Wallet page.
    // Connecting never submits a transfer; the next explicit click signs
    // only after the server binding and unsigned payload are both ready.
    if (!verifiedSessionReady) {
      if (walletConnectionPending || walletConnectInProgress.current) return;
      if (walletSession) {
        setError(t(expectedResumeAddress ? "wallet.primary_mismatch" : "wallet.restore_requires_proof"));
        return;
      }
      if (!walletsMe.data || walletsMe.isError) {
        setError(t("common.data_unavailable"));
        return;
      }
      walletConnectInProgress.current = true;
      setOpeningWallet(true);
      try {
        if (linkedPrimaryAddress) {
          setExpectedResumeAddress(linkedPrimaryAddress);
          await props.onResumeWallet(linkedPrimaryAddress);
        } else {
          if (walletsMe.data.wallets.some(wallet => wallet.is_active && wallet.proof_verified === true)) {
            setError(t("wallet.primary_empty"));
            return;
          }
          await props.onConnectWallet();
        }
      } catch (caught) {
        setError(isUserRejected(caught)
          ? t("wallet.connection_rejected") : t("wallet.connection_failed"));
      } finally {
        walletConnectInProgress.current = false;
        setOpeningWallet(false);
      }
      return;
    }
  }

  return (
    <Modal
      open={props.open}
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
        {!walletOpened ? (
          <>
            <label className="efhc-direct-deposit_exchange-title">
              <span>{t("deposit.amount_label")}</span>
              <div className="efhc-direct-deposit_amount-control">
                <input
                  type="text"
                  inputMode="decimal"
                  autoComplete="off"
                  value={amount}
                  disabled={transactionPhase === "signing" || manualStatusRequested}
                  data-direct-deposit-amount="efhc-jetton"
                  placeholder={t("deposit.amount_placeholder")}
                  aria-invalid={!amountValid}
                  onChange={(event) => {
                    preparationRevision.current += 1;
                    setPreparedDeposit(null);
                    setPreparing(false);
                    setTransactionPhase("idle");
                    setAmount(event.target.value);
                    setError(null);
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
        ) : null}

        {transactionPhase === "signing" ? (
          <div
            className="efhc-tonconnect-transaction is-signing"
            role="status"
            aria-live="polite"
            data-tonconnect-transaction="signing"
            data-wallet-transaction="signing"
          >
            <span aria-hidden="true">↻</span>
            <div>
              <strong>{t("wallet.transaction_signing")}</strong>
            </div>
          </div>
        ) : null}

        {notice && showNotice ? (
          <div
            className={`efhc-tonconnect-transaction is-${notice.kind}`}
            role="status"
            aria-live="polite"
            data-tonconnect-transaction={notice.kind === "rejected" ? "rejected" : undefined}
            data-wallet-transaction={notice.kind === "rejected" ? "rejected" : undefined}
            data-direct-deposit-status={notice.kind === "confirmed" ? "confirmed" : undefined}
          >
            <span>
              <button
                type="button"
                className="efhc-tonconnect-dismiss"
                aria-label={t("common.close")}
                onClick={() => setDismissedNotice(noticeKey)}
              >×</button>
            </span>
            <div>
              <strong>{notice.title}</strong>
              {notice.detail ? <p>{notice.detail}</p> : null}
            </div>
          </div>
        ) : null}

        {(walletOpened || manualStatusRequested) && !confirmed ? (
          <div
            className="efhc-direct-deposit_status is-checking"
            role="status"
            aria-live="polite"
            data-direct-deposit-status="checking"
          >
            <span className="efhc-direct-deposit_status-icon">↻</span>
            <div>
              <strong>{t("deposit.status_checking_title")}</strong>
            </div>
          </div>
        ) : null}

        <div className="efhc-direct-deposit_actions source-row">
          {!walletOpened ? (
            <Button
              variant="primary"
              disabled={!transferReady}
              className="source-button"
              data-direct-deposit-action="send-efhc-jetton"
              onClick={() => void sendDirectEfhcDeposit()}
            >
              {transactionPhase === "signing" ? t("wallet.transaction_signing") : t("deposit.direct_send_efhc")}
            </Button>
          ) : null}
          {!walletOpened && !manualStatusRequested && !verifiedSessionReady && globalId && restoreSettled && !walletSession ? (
            <Button variant="secondary" className="source-button secondary"
              data-direct-deposit-action="restore-wallet"
              disabled={walletConnectionPending || !walletsMe.data || walletsMe.isError}
              onClick={() => void restoreDepositWallet()}>
              {openingWallet || modalOpened ? t("wallet.connection_waiting")
                : linkedPrimaryAddress ? t("deposit.direct_open_wallet") : t("wallet.connect_button")}
            </Button>
          ) : null}
          {!walletOpened && !manualStatusRequested && verifiedSessionReady && !preparedDeposit
            && (transactionPhase === "error" || transactionPhase === "rejected") ? (
            <Button variant="secondary" className="source-button secondary"
              data-direct-deposit-action="retry-preparation"
              disabled={preparing || walletConnectionPending || !amountValid}
              onClick={() => void prepareDirectEfhcDeposit()}>
              {t("common.refresh")}
            </Button>
          ) : null}
          {(walletOpened || manualStatusRequested) && !confirmed && globalId ? (
            <Button
              variant={walletOpened ? "primary" : "secondary"}
              disabled={checkingOnChain || statusQ.isFetching || transactionPhase === "signing"}
              className="source-button secondary"
              data-direct-deposit-action="check-status"
              onClick={() => void checkDepositOnChain()}
            >
              {checkingOnChain
                ? t("common.loading")
                : t("deposit.status_retry")}
            </Button>
          ) : null}
          <Button variant="secondary" className="source-button secondary" data-direct-deposit-action="cancel" onClick={props.onClose} disabled={openingWallet || preparing || openDeposit.isPending || transactionPhase === "signing"}>
            {confirmed ? t("common.close") : t("common.cancel")}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

/* Direct deposit = EFHC jetton -> EFHCm only. */
