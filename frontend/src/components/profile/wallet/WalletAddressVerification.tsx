import React, { useContext, useEffect, useRef, useState } from "react";
import { useT } from "../../../hooks/useT";
import { LayoutContext } from "../../Layout";
import { Address } from "@ton/core/dist/address/Address";
import type { WalletView } from "../../../lib/wallet-provider";
import { walletPresentation, shortWalletAddress } from "../../../lib/wallet-provider/walletPresentation";
import styles from "../wallet-cards.module.css";

type Props = {
  address: string;
  projectTest?: boolean;
  walletApp?: string | null;
  walletRegistry?: readonly WalletView[];
  label?: string;
  selection?: {
    onSelect: () => void;
    pressed?: boolean;
    disabled?: boolean;
    linkedWalletId?: string;
  };
};

type CopyState = "idle" | "copied" | "failed";

export function publicWalletAddress(address: string, projectTest: boolean): string | null {
  try {
    const parsed = Address.parse(address);
    if (!Address.isRaw(address)) {
      const friendly = Address.parseFriendly(address);
      // A test-only identity must never be presented as a live mainnet recipient.
      if (friendly.isTestOnly && !projectTest) return null;
    }
    return parsed.toString({ bounceable: false, urlSafe: true, testOnly: projectTest });
  } catch {
    return null;
  }
}

export function WalletAddressVerification({ address, projectTest = false, walletApp, walletRegistry = [], label, selection }: Props) {
  const publicAddress = publicWalletAddress(address, projectTest);
  const presentation = walletPresentation(walletApp, walletRegistry);
  const t = useT();
  const ctx = useContext(LayoutContext);
  const [copyState, setCopyState] = useState<CopyState>("idle");
  const resetTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => () => {
    if (resetTimerRef.current !== null) {
      clearTimeout(resetTimerRef.current);
    }
  }, []);

  function scheduleIdleReset() {
    if (resetTimerRef.current !== null) {
      clearTimeout(resetTimerRef.current);
    }
    resetTimerRef.current = setTimeout(() => {
      setCopyState("idle");
      resetTimerRef.current = null;
    }, 1400);
  }

  async function copyAddress() {
    try {
      if (!publicAddress || !navigator.clipboard?.writeText) {
        throw new Error("clipboard_unavailable");
      }
      await navigator.clipboard.writeText(publicAddress);
      setCopyState("copied");
      scheduleIdleReset();
      ctx.toast(t("wallet.address_copied"), "success");
    } catch {
      setCopyState("failed");
      scheduleIdleReset();
      ctx.toast(t("wallet.copy_address_failed"), "error");
    }
  }

  const liveMessage = copyState === "copied"
    ? t("wallet.address_copied")
    : copyState === "failed"
      ? t("wallet.copy_address_failed")
      : "";

  const identity = <>
    {label ? <small>{label}</small> : null}
    <code title={publicAddress ?? undefined}>{publicAddress ? shortWalletAddress(publicAddress) : "—"}</code>
    <small>{presentation.name}</small>
  </>;

  return (
    <div className={`efhc-wallet-address-zone ${styles.walletIdentity}`}
      data-wallet-identity="true"
      data-active={selection?.pressed === undefined ? undefined : String(selection.pressed)}>
      {selection ? (
        <button type="button" className={`${styles.walletIdentityText} ${styles.walletSelect}`}
          disabled={selection.disabled || !publicAddress} aria-pressed={selection.pressed}
          aria-label={`${label || presentation.name}: ${publicAddress ?? ""}`}
          data-linked-wallet-id={selection.linkedWalletId}
          data-active={selection.pressed === undefined ? undefined : String(selection.pressed)}
          onClick={selection.onSelect}>{identity}</button>
      ) : <div className={styles.walletIdentityText}>{identity}</div>}
      <button
        type="button"
        className={`efhc-wallet-address-control standalone-wallet-address ${styles.walletCopy}`}
        data-wallet-address-copy-control="true"
        data-wallet-copy-keyboard="native-button"
        data-wallet-address-presentation="compact"
        data-wallet-copy-full-address="true"
        data-copy-state={copyState}
        aria-label={`${t("wallet.copy_address")}: ${publicAddress ?? ""}`}
        disabled={!publicAddress}
        title={t("wallet.copy_address")}
        onClick={(event) => { event.stopPropagation(); void copyAddress(); }}
      >
        <svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          {copyState === "copied" ? <path d="m5 12 4 4 10-10" /> : <><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" /></>}
        </svg>
        <span
          className="efhc-wallet-copy-feedback standalone-wallet-copy-feedback"
          data-visible={copyState === "copied" ? "true" : "false"}
          aria-hidden={copyState === "copied" ? undefined : true}
        >
          {t("wallet.copied")}
        </span>
      </button>
      <span
        className="sr-only"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        {liveMessage}
      </span>
    </div>
  );
}
