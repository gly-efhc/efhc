import type { TonProofPayloadResponse } from "../../../services/tonConnect.service";
import type { TonWalletTransaction } from "../../ton/tx";
import type { TonConnectUI } from "@tonconnect/ui";
import {
  bindVerifiedTonConnectWallet,
  disconnectTonConnect,
  fetchTonConnectWallets,
  isTonConnectUserRejected,
  prepareTonProof,
  sendTonConnectTransaction,
  TonConnectUserRejectedError,
} from "../../tonconnect";
import { GENESIS_WALLET_CHAIN, isGenesisTestRuntime, requireGenesisWalletNetwork } from "../../ton/testnet-guard";
import {
  WalletAdapterUnavailableError,
  WalletUserRejectedError,
  type PreparedWalletProof,
  type WalletAdapter,
  type WalletSession,
} from "../types";

function providerName(wallet: TonConnectUI["wallet"]): string {
  const value = [
    wallet?.device?.appName,
    wallet && "appName" in wallet ? wallet.appName : undefined,
    wallet && "name" in wallet ? wallet.name : undefined,
    wallet?.device?.platform,
  ].find((item) => typeof item === "string" && item.trim());
  return value
    ? String(value).trim().toLowerCase()
    : "tonconnect-wallet";
}

export function createTonConnectAdapter(args: {
  tonConnectUI: TonConnectUI | null;
  wallet: TonConnectUI["wallet"];
  address: string;
  restoreSettled: boolean;
  modalOpened: boolean;
}): WalletAdapter {
  const session = (): WalletSession | null => {
    const address = String(
      args.wallet?.account?.address || "",
    ).trim();
    // The wallet object is one atomic SDK snapshot. A separately published
    // address hook must not be combined with a newer/older wallet object.
    if (!args.wallet || !address) return null;
    return {
      adapterId: "tonconnect",
      address,
      providerName: providerName(args.wallet),
      raw: args.wallet,
    };
  };

  const requireUi = () => {
    if (!args.tonConnectUI) {
      throw new WalletAdapterUnavailableError("tonconnect");
    }
    return args.tonConnectUI;
  };

  return {
    id: "tonconnect",
    label: "TON Connect",
    getSnapshot() {
      return {
        available: Boolean(args.tonConnectUI),
        restoreSettled: args.restoreSettled,
        modalOpened: args.modalOpened,
        session: session(),
      };
    },
    subscribe() {
      // @tonconnect/ui-react hooks provide reactive updates.
      return () => undefined;
    },
    async listWallets() {
      const ui = requireUi();
      const wallets = await fetchTonConnectWallets(ui);
      return wallets.map((wallet) => ({
        ...wallet,
        adapterId: "tonconnect" as const,
      }));
    },
    async prepareProof(): Promise<PreparedWalletProof | null> {
      const ui = requireUi();
      const proof = await prepareTonProof(ui);
      return proof
        ? { adapterId: "tonconnect", value: proof }
        : null;
    },
    async connect(wallet) {
      const ui = requireUi();
      // Targeted resume accepts only an official registry app, no custom links.
      if (wallet && (args.wallet || wallet.adapterId !== "tonconnect")) {
        throw new Error("TONCONNECT_LINKED_RESUME_REQUIRES_DISCONNECTED_SESSION");
      }
      if (isGenesisTestRuntime()) {
        if (typeof ui.setConnectionNetwork !== "function") {
          throw new Error("TON_TESTNET_NETWORK_GUARD_UNAVAILABLE");
        }
        // The official SDK rejects a different chain during connect.
        // This must happen before opening the modal, not after signing.
        if (!args.wallet) ui.setConnectionNetwork(GENESIS_WALLET_CHAIN);
        if (args.wallet?.account?.chain !== undefined) {
          requireGenesisWalletNetwork(args.wallet.account.chain);
        }
      }
      if (wallet) {
        // Registry metadata is supplied by the provider; SDK validates app key.
        if (!wallet.walletKey || typeof ui.openSingleWalletModal !== "function") {
          throw new Error("TONCONNECT_LINKED_TRANSPORT_UNAVAILABLE");
        }
        ui.setConnectRequestParameters(null);
        await ui.openSingleWalletModal(wallet.walletKey);
        return;
      }
      if (typeof ui.openModal !== "function") {
        throw new Error("TONCONNECT_OFFICIAL_MODAL_UNAVAILABLE");
      }
      await ui.openModal();
    },
    async bindWallet(proofState: PreparedWalletProof | null) {
      // A binding is authoritative only after a verified server TonProof.
      const current = session();
      if (
        !current
        || proofState?.adapterId !== "tonconnect"
      ) {
        return null;
      }
      return await bindVerifiedTonConnectWallet(
        current.raw,
        proofState.value as TonProofPayloadResponse,
      );
    },
    async disconnect() {
      await disconnectTonConnect(requireUi());
    },
    async sendTransaction(tx: TonWalletTransaction) {
      // User-confirmed transactions use the actual wallet transport and the
      // existing upstream business-contract checks; no Pages blanket block.
      try {
        const out = await sendTonConnectTransaction(requireUi(), tx, args.wallet);
        return { ...out, provider: "tonconnect" as const };
      } catch (error) {
        if (
          error instanceof TonConnectUserRejectedError
          || isTonConnectUserRejected(error)
        ) {
          throw new WalletUserRejectedError("tonconnect");
        }
        throw error;
      }
    },
    isUserRejected(error: unknown) {
      return error instanceof WalletUserRejectedError
        || error instanceof TonConnectUserRejectedError
        || isTonConnectUserRejected(error);
    },
  };
}
