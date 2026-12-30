import type { TonConnectUI } from "@tonconnect/ui";
import type { Lang } from "./i18n";
import { assertFreshTonProofChallenge } from "./ton/ton-proof-challenge";
import {
  requireGenesisTransactionNetwork,
  requireGenesisWalletNetwork,
} from "./ton/testnet-guard";
import {
  checkTonProofEnvelope,
  connectVerifiedTonWallet,
  getTonProofPayload,
  type TonProofPayloadResponse,
} from "../services/tonConnect.service";
import type { DbId } from "../types/db-id";

export type TonConnectWalletView = {
  walletKey: string;
  name: string;
  appName: string | null;
  imageUrl: string | null;
  aboutUrl: string | null;
  universalUrl?: string | null;
  platforms?: string[];
  embedded: boolean;
  injected: boolean;
};

export type TonConnectConnectionPhase =
  | "restoring"
  | "disconnected"
  | "proof_ready"
  | "connecting"
  | "verifying"
  | "connected"
  | "rejected"
  | "error";

export type TonConnectTransactionPhase =
  | "idle"
  | "signing"
  | "signed"
  | "rejected"
  | "error";

export class TonConnectUserRejectedError extends Error {
  readonly explicitRpcRejection: boolean;

  constructor(explicitRpcRejection = false) {
    super("TONCONNECT_USER_REJECTED");
    this.name = "TonConnectUserRejectedError";
    this.explicitRpcRejection = explicitRpcRejection;
  }
}

// Raised only before the official SDK sendTransaction is invoked.
export class TonConnectNotDispatchedError extends Error {
  constructor(cause: unknown) {
    super(cause instanceof Error ? cause.message : "TONCONNECT_NOT_DISPATCHED");
    this.name = "TonConnectNotDispatchedError";
  }
}

// Only the SDK's concrete UserRejectsError or the exact RPC response code
// qualifies as an explicit refusal. Message text is presentation-only.
export function isExplicitTonConnectRpcRejection(error: unknown): boolean {
  // The SDK class may be supplied by a distinct dependency instance. Match
  // its Error prototype exactly, never a caller-controlled name/message field.
  if (error instanceof Error && Object.getPrototypeOf(error)?.constructor?.name === "UserRejectsError") return true;
  if (!error || typeof error !== "object") return false;
  const value = error as { code?: unknown; walletError?: { code?: unknown } };
  return (value.walletError?.code ?? value.code) === 300;
}

export function tonConnectLanguage(lang: Lang): string {
  if (lang === "ru") return "ru";
  if (lang === "uk") return "uk";
  if (lang === "tr") return "tr";
  if (lang === "de") return "de";
  if (lang === "fr") return "fr";
  if (lang === "es") return "es";
  return "en";
}

export function tonConnectTheme(
  themeMode: "auto" | "dark" | "light",
  tgScheme: "light" | "dark" | null = null,
): string {
  if (themeMode === "dark") return "DARK";
  if (themeMode === "light") return "LIGHT";
  if (tgScheme === "light") return "LIGHT";
  return "DARK";
}

export async function prepareTonProof(
  tonConnectUI: TonConnectUI,
): Promise<TonProofPayloadResponse | null> {
  if (!tonConnectUI?.setConnectRequestParameters) return null;
  tonConnectUI.setConnectRequestParameters({ state: "loading" });
  try {
    const out = await getTonProofPayload();
    assertFreshTonProofChallenge(out, window.location.hostname);
    tonConnectUI.setConnectRequestParameters({
      state: "ready",
      value: { tonProof: out.ton_proof_payload },
    });
    return out;
  } catch {
    tonConnectUI.setConnectRequestParameters(null);
    return null;
  }
}

export function proofEnvelope(
  wallet: any,
  proofState: TonProofPayloadResponse | null,
): Record<string, unknown> | null {
  const proof = wallet?.connectItems?.tonProof?.proof;
  const address = String(wallet?.account?.address || "").trim();
  if (!proofState || !proof || !address) return null;
  // Never bind a restored or stale signature to a newly issued challenge.
  // The backend still verifies the signed payload and its cryptographic proof.
  if (String(proof.payload ?? "") !== proofState.ton_proof_payload) return null;
  requireGenesisWalletNetwork(wallet?.account?.chain);
  return {
    address,
    wallet_app: walletTransportAppName(wallet),
    payload_token: proofState.payload_token,
    public_key: wallet?.account?.publicKey || null,
    network: wallet?.account?.chain || null,
    proof: {
      timestamp: Number(proof.timestamp || 0),
      domain: proof.domain,
      signature: String(proof.signature || ""),
      payload: String(proof.payload || ""),
      state_init: wallet?.account?.walletStateInit || null,
    },
  };
}

function boundedWalletDisplayName(value: unknown): string | null {
  if (typeof value !== "string" || !value.trim()) return null;
  return value.trim().slice(0, 64);
}

function walletTransportAppName(wallet: any): string | null {
  const value = [wallet?.device?.appName, wallet?.appName].find(
    (item) => typeof item === "string" && item.trim().length > 0,
  );
  if (typeof value !== "string") return null;
  const appName = value.trim().slice(0, 64);
  const normalized = appName.toLowerCase().replace(/[^a-z0-9]+/g, "");
  // Upstream technical ID remains mytonwallet; legacy aliases normalize to it.
  if (normalized === "mywallet" || normalized === "mytonwallet") return "mytonwallet";
  return appName;
}

function newIdempotencyKey(prefix: string): string {
  const uuid = globalThis.crypto?.randomUUID?.();
  if (uuid) return `${prefix}:${uuid}`;
  const random = Math.random().toString(16).slice(2);
  return `${prefix}:${Date.now()}:${random}`;
}

export async function submitTonProofEnvelope(
  wallet: any,
  proofState: TonProofPayloadResponse | null,
): Promise<{
  accepted: boolean;
  cryptographically_verified: boolean;
} | null> {
  const body = proofEnvelope(wallet, proofState);
  if (!body) return null;
  const {
    wallet_app: _walletApp,
    ...proofOnlyBody
  } = body;
  return await checkTonProofEnvelope(proofOnlyBody);
}

export async function bindVerifiedTonConnectWallet(
  wallet: any,
  proofState: TonProofPayloadResponse | null,
): Promise<{
  wallet_id: DbId;
  wallet_address: string;
  is_connected: boolean;
} | null> {
  const body = proofEnvelope(wallet, proofState);
  if (!body) return null;
  return await connectVerifiedTonWallet({
    idempotencyKey: newIdempotencyKey("tonconnect-bind"),
    body,
  });
}

export async function bindTonConnectWallet(
  wallet: any,
  proofState?: TonProofPayloadResponse | null,
) {
  return await bindVerifiedTonConnectWallet(
    wallet,
    proofState || null,
  );
}

export async function fetchTonConnectWallets(
  tonConnectUI: TonConnectUI,
): Promise<TonConnectWalletView[]> {
  const e2eDisabled =
    process.env.NEXT_PUBLIC_EFHC_E2E_DISABLE_TONCONNECT_RESTORE === "1"
    && process.env.NEXT_PUBLIC_EFHC_PAGES_PREVIEW !== "1";
  if (e2eDisabled) return [];
  if (!tonConnectUI?.getWallets) return [];
  const raw = await tonConnectUI.getWallets();
  const items = Array.isArray(raw) ? raw : [];
  return items
    .map((item: any) => ({
      walletKey: String(item?.appName || item?.name || "TON wallet").trim(),
      name: boundedWalletDisplayName(item?.name || item?.appName)
        || "TON wallet",
      appName: item?.appName ? String(item.appName) : null,
      imageUrl: item?.imageUrl ? String(item.imageUrl) : null,
      aboutUrl: item?.aboutUrl ? String(item.aboutUrl) : null,
      universalUrl: item?.universalLink ? String(item.universalLink) : null,
      platforms: Array.isArray(item?.platforms) ? item.platforms.map((value: unknown) => String(value)) : [],
      embedded: Boolean(item?.embedded),
      injected: Boolean(item?.injected),
    }))
    .sort((a, b) => {
      const rank = (w: TonConnectWalletView): number =>
        w.embedded ? 0 : w.injected ? 1 : 2;
      return rank(a) - rank(b) || a.name.localeCompare(b.name);
    });
}

export async function waitTonConnectRestore(
  tonConnectUI: TonConnectUI,
): Promise<boolean> {
  try {
    if (typeof tonConnectUI?.connectionRestored?.then === "function") {
      return Boolean(await tonConnectUI.connectionRestored);
    }
  } catch {
    return false;
  }
  return false;
}

export function isTonConnectUserRejected(error: unknown): boolean {
  const value = error as {
    code?: number | string;
    name?: string;
    message?: string;
    walletError?: { code?: number | string };
  } | null;
  const code = String(value?.walletError?.code ?? value?.code ?? "").toUpperCase();
  const name = String(value?.name ?? "").toUpperCase();
  const message = String(value?.message ?? "").toUpperCase();
  return code === "300"
    || name === "USERREJECTSERROR"
    || name.includes("USER_REJECT")
    || message.includes("USER_REJECT")
    || message.includes("USER DECLINED")
    || message.includes("USER REJECTED");
}

/** Preserve the official RPC classification without exposing wallet messages,
 * bridge URLs, account data, or signed payloads to the application UI.
 * A transport/internal failure does not prove that no broadcast occurred.
 */
export function classifyTonConnectSendError(error: unknown): string {
  const value = error as {
    code?: string | number;
    name?: string;
    message?: string;
    walletError?: { code?: string | number; message?: string };
  } | null;
  const code = String(value?.walletError?.code ?? value?.code ?? "");
  const name = String(value?.name ?? "");
  const messages = [value?.walletError?.message, value?.message]
    .filter((message): message is string => typeof message === "string");
  if (messages.some(message => /insufficient[_\s-]*(?:funds|balance)|not enough (?:funds|balance)/i.test(message))) {
    return "WALLET_INSUFFICIENT_FUNDS";
  }
  if (code === "1" || name === "BadRequestError") return "TONCONNECT_BAD_REQUEST";
  if (code === "100" || name === "UnknownAppError" || name === "WalletNotConnectedError") {
    return "TONCONNECT_SESSION_UNAVAILABLE";
  }
  if (code === "400" || name === "MethodNotSupportedError") return "TONCONNECT_METHOD_UNSUPPORTED";
  return "TONCONNECT_OUTCOME_UNKNOWN";
}

export async function sendTonConnectTransaction(
  tonConnectUI: TonConnectUI,
  tx: unknown,
  wallet: unknown = null,
): Promise<{ boc: string | null; traceId: string | null }> {
  const request = tx as { network?: unknown } | null;
  const connected = wallet as { account?: { chain?: unknown } } | null;
  try {
    requireGenesisTransactionNetwork(
      request?.network, connected?.account?.chain,
    );
  } catch (error) {
    throw new TonConnectNotDispatchedError(error);
  }
  let out: unknown;
  try {
    out = await tonConnectUI.sendTransaction(tx as Parameters<TonConnectUI["sendTransaction"]>[0]);
  } catch (error) {
    const explicitRpcRejection = isExplicitTonConnectRpcRejection(error);
    if (explicitRpcRejection || isTonConnectUserRejected(error)) {
      throw new TonConnectUserRejectedError(explicitRpcRejection);
    }
    const failure = classifyTonConnectSendError(error);
    // No raw error, wallet address, memo, BOC, or authentication data in logs.
    console.warn("EFHC_TONCONNECT_SEND_OUTCOME", failure);
    throw new Error(failure);
  }
  {
    // The SDK SendTransactionResponse requires a signed BOC. A malformed
    // fulfilled RPC response is not a successful wallet-sign acknowledgement.
    if (!out || typeof out !== "object" || !("boc" in out) || typeof out.boc !== "string" || !out.boc.trim()) {
      throw new Error("TONCONNECT_TRANSACTION_RESPONSE_INVALID");
    }
    const record = (out || {}) as Record<string, unknown>;
    return {
      boc: typeof record.boc === "string" ? record.boc : null,
      traceId: typeof record.traceId === "string"
        ? record.traceId
        : null,
    };
  }
}

export async function disconnectTonConnect(
  tonConnectUI: TonConnectUI,
): Promise<void> {
  if (!tonConnectUI?.disconnect) return;
  await tonConnectUI.disconnect();
}
