import { LoadingIndicator } from "../ui/LoadingIndicator";
import styles from "./wallet-cards.module.css";
import { useInterfaceVariantSurface } from "../../hooks/useInterfaceVariantSurface";
import React, { useMemo } from "react";
import type {
  WalletConnectionPhase,
  WalletView,
} from "../../lib/wallet-provider";
import { useT } from "../../hooks/useT";
import { TelegramInfoBlock } from "../ui/telegram/TelegramInfoBlock";
import { Button } from "../ui/Button";
import {
  WalletListItem,
  type WalletListItemModel,
} from "./wallet/WalletListItem";
import { WalletPrimaryCard } from "./wallet/WalletPrimaryCard";
import type { DbId } from "../../types/db-id";
import { sameTonAddress } from "../../lib/wallet-provider/primaryWalletRouting";

type Props = {
  wallets: WalletListItemModel[];
  walletsLoading: boolean;
  walletsError: string | null;
  walletHint?: string | null;
  sessionConnected: boolean;
  sessionWalletAddress?: string | null;
  sessionRestoring: boolean;
  tonProofAccepted: boolean;
  connectionPhase: WalletConnectionPhase;
  availableWallets?: readonly WalletView[];
  onConnect: (mode?: "binding") => void;
  retainedWalletAddresses?: readonly string[];
  onSelectSession?: (address: string) => void;
  onDisconnectSession: () => void;
  onMakePrimary: (id: DbId) => void;
  onRemove: (id: DbId) => void;
  hapticsEnabled: boolean;
};

export function ProfileWalletSection(props: Props) {
  const t = useT();
  const serverBoundWallets = useMemo(
    () => props.wallets
      .filter((wallet) => (
        (wallet.is_active && wallet.proof_verified === true) ||
        (wallet.is_active && wallet.is_project_test === true)
      ))
      .slice()
      .sort((left, right) => Number(right.is_primary) - Number(left.is_primary)),
    [props.wallets],
  );
  const serverPrimaryWallet = useMemo(
    () => serverBoundWallets.find((wallet) => wallet.is_primary) || null,
    [serverBoundWallets],
  );
  const additionalBoundWallets = useMemo(
    () => serverBoundWallets.filter((wallet) => wallet.id !== serverPrimaryWallet?.id),
    [serverBoundWallets, serverPrimaryWallet?.id],
  );
  const liveSessionWallet = useMemo(
    () => props.sessionConnected && props.sessionWalletAddress
      ? serverBoundWallets.find((wallet) => (
          wallet.proof_verified === true && sameTonAddress(wallet.wallet_address, props.sessionWalletAddress)
        )) || null
      : null,
    [props.sessionConnected, props.sessionWalletAddress, serverBoundWallets],
  );
  const liveSessionWalletId = liveSessionWallet?.id ?? null;
  const selectSession = (wallet: WalletListItemModel | null) => wallet && wallet.id !== liveSessionWalletId
    && !props.sessionRestoring && props.connectionPhase !== "connecting" && props.connectionPhase !== "verifying"
    && props.retainedWalletAddresses?.some(address => sameTonAddress(address, wallet.wallet_address))
    && props.onSelectSession ? () => props.onSelectSession?.(wallet.wallet_address) : undefined;
  const walletSurface = useInterfaceVariantSurface<HTMLDivElement>("WG");

  return (
    <div
      ref={walletSurface.ref}
      {...walletSurface.handlers}
      className="efhc-wallet-trust-section space-y-3"
      data-public-visual-trust="profile-wallet-history-faq"
      data-public-surface="wallet"
      data-wallet-list-only="1305"
    >
      {props.walletsError ? (
        <TelegramInfoBlock
          role="alert"
          data-user-feedback-kind="error"
          data-wallet-error-microcopy="safe-1306"
        >
          {t("wallet.error_body")}
        </TelegramInfoBlock>
      ) : null}

      {(props.connectionPhase === "error" || props.connectionPhase === "rejected")
        && props.walletHint ? (
          <TelegramInfoBlock
            role="alert"
            data-user-feedback-kind="error"
            data-wallet-connection-feedback="safe"
          >
            {props.walletHint}
          </TelegramInfoBlock>
        ) : null}
      <div className="standalone-wallet-layout">
        <div
          className="source-card-title efhc-wallet-section-heading"
          data-wallet-section-heading="linked"
        >
          {t("wallet.linked_wallets")}
        </div>
        <Button
          variant="secondary"
          className="w-full efhc-wallet-connect-cta source-button wide secondary"
          data-wallet-provider-action="connect"
          data-linked-wallets={serverBoundWallets.length > 0 ? "present" : "empty"}
          disabled={props.sessionRestoring || props.walletsLoading || Boolean(props.walletsError) || props.connectionPhase === "restoring" || props.connectionPhase === "connecting" || props.connectionPhase === "verifying"}
          onClick={() => props.onConnect("binding")}
        >
          {props.sessionRestoring || props.connectionPhase === "restoring" || props.connectionPhase === "connecting" || props.connectionPhase === "verifying"
            ? t("wallet.connection_waiting")
            : props.sessionConnected ? t("portal.browser_shop.change_wallet") : t("wallet.connect_button")}
        </Button>
        <span className="sr-only" role="status" aria-live="polite">
          {props.walletHint || ""}
        </span>
        <div className={`standalone-wallet-list ${styles.boundCards}`}>
        {props.walletsLoading ? (
          <LoadingIndicator label={t("wallet.loading_wallets_body")} />
        ) : null}
        {!props.walletsLoading && !props.walletsError && serverBoundWallets.length === 0 ? (
          <div className="source-muted" data-user-feedback-kind="neutral">{t("wallet.no_active_linked")}</div>
        ) : null}
        <WalletPrimaryCard
          wallet={serverPrimaryWallet}
          walletRegistry={props.availableWallets}
          sessionOwned={Boolean(serverPrimaryWallet && serverPrimaryWallet.id === liveSessionWalletId)}
          onSelectSession={selectSession(serverPrimaryWallet)}
          onRemove={props.onRemove}
          hapticsEnabled={props.hapticsEnabled}
        />
        {additionalBoundWallets.map((wallet) => (
          <WalletListItem
            key={wallet.id}
            wallet={wallet}
            walletRegistry={props.availableWallets}
            sessionOwned={wallet.id === liveSessionWalletId}
            onSelectSession={selectSession(wallet)}
            onMakePrimary={props.onMakePrimary}
            onRemove={props.onRemove}
            hapticsEnabled={props.hapticsEnabled}
            />
        ))}
        </div>
      </div>
    </div>
  );
}
