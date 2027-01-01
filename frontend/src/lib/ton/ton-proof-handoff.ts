import { assertFreshTonProofChallenge } from "./ton-proof-challenge";
import type { PreparedWalletProof } from "../wallet-provider/types";

/**
 * Ephemeral TON Proof handshake across Android wallet app switches.
 *
 * The wallet transport may restore after the browser WebView was recreated.
 * Persist ONLY the previously issued public challenge and its server-bound
 * proof token in the same tab's sessionStorage; never store a wallet signature,
 * signed transaction, session JWT, private key or cross-owner binding.
 * Backend cryptographic verification remains authoritative.
 */
const KEY = "efhc.tonconnect.pending-proof";

type HandoffRecord = {
  v: 1;
  ownerGlobalId: string;
  hostname: string;
  proof: PreparedWalletProof;
};

export type HandoffStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export function browserTonProofStorage(): HandoffStorage | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

export function clearPendingTonProof(storage: HandoffStorage | null): void {
  try {
    storage?.removeItem(KEY);
  } catch {
    // Storage may be blocked in privacy mode; never block TON Connect itself.
  }
}

function validOwner(value: string): boolean {
  return /^\d{10}$/.test(value) && value !== "0000000000";
}

function isValidProof(value: unknown, hostname: string): value is PreparedWalletProof {
  if (!value || typeof value !== "object") return false;
  const proof = value as PreparedWalletProof;
  if (proof.adapterId !== "tonconnect" || !proof.value || typeof proof.value !== "object") return false;
  const challenge = proof.value as {
    domain?: string;
    expires_at?: string;
    ton_proof_payload?: string;
    payload_token?: string;
  };
  if (typeof challenge.domain !== "string"
    || typeof challenge.expires_at !== "string"
    || typeof challenge.ton_proof_payload !== "string"
    || typeof challenge.payload_token !== "string") return false;
  try {
    assertFreshTonProofChallenge(
      {
        domain: challenge.domain,
        expires_at: challenge.expires_at,
        ton_proof_payload: challenge.ton_proof_payload,
        payload_token: challenge.payload_token,
      },
      hostname,
    );
    return true;
  } catch {
    return false;
  }
}

export function savePendingTonProof(
  storage: HandoffStorage | null,
  ownerGlobalId: string,
  hostname: string,
  proof: PreparedWalletProof | null,
): void {
  clearPendingTonProof(storage);
  if (!storage || !validOwner(ownerGlobalId) || !isValidProof(proof, hostname)) return;
  const record: HandoffRecord = { v: 1, ownerGlobalId, hostname, proof };
  try {
    storage.setItem(KEY, JSON.stringify(record));
  } catch {
    // Connection must still work if sessionStorage is unavailable.
  }
}

export function loadPendingTonProof(
  storage: HandoffStorage | null,
  ownerGlobalId: string,
  hostname: string,
): PreparedWalletProof | null {
  if (!storage) return null;
  try {
    const raw = storage.getItem(KEY);
    if (!raw) return null;
    const record = JSON.parse(raw) as HandoffRecord;
    if (record?.v === 1
      && validOwner(ownerGlobalId)
      && record.ownerGlobalId === ownerGlobalId
      && record.hostname === hostname
      && isValidProof(record.proof, hostname)) {
      return record.proof;
    }
  } catch {
    // Malformed or unavailable storage must not create an authenticated wallet.
  }
  clearPendingTonProof(storage);
  return null;
}

/** Signed SDK payload recovery is a routing hint only. The backend alone
 * authenticates the opaque owner tag, HMAC, nonce and wallet signature. */
function bindingClaims(token: unknown, hostname: string, nowMs = Date.now()): { n: string; e: number } | null {
  if (typeof token !== "string" || token.length > 768) return null;
  const host = hostname.toLowerCase().replace(/\.$/, "");
  if (!host) return null;
  const compact = /^efhc_bind_compact\.([A-Za-z0-9_-]{24})\.([1-9][0-9]{0,11})\.[0-9a-f]{64}$/.exec(token);
  if (compact) {
    const e = Number(compact[2]);
    // This is only a recovery hint. Compact HMAC binds the canonical
    // domain, owner and network on the backend, never in the browser.
    return token.length <= 128 && Number.isSafeInteger(e)
      && e * 1000 > nowMs + 30_000 && e * 1000 <= nowMs + 11 * 60_000
      ? { n: compact[1], e } : null;
  }
  const parts = /^efhc_bind_recover\.([A-Za-z0-9_-]+)\.[0-9a-f]{64}$/.exec(token);
  if (!parts) return null;
  try {
    const encoded = parts[1];
    const raw = atob(encoded.replace(/-/g, "+").replace(/_/g, "/"));
    const claims = JSON.parse(raw) as { v?: unknown; d?: unknown; n?: unknown; e?: unknown; c?: unknown };
    if (claims.v !== 2 || claims.d !== host || claims.c !== "-239"
      || typeof claims.n !== "string" || !/^[A-Za-z0-9_-]{16,128}$/.test(claims.n)
      || typeof claims.e !== "number" || !Number.isSafeInteger(claims.e)
      || claims.e * 1000 <= nowMs + 30_000 || claims.e * 1000 > nowMs + 11 * 60_000) return null;
    return { n: claims.n, e: claims.e };
  } catch { return null; }
}
export function bindingChallengeId(proof: PreparedWalletProof | null, hostname: string): string | null {
  if (proof?.adapterId !== "tonconnect" || !proof.value || typeof proof.value !== "object") return null;
  const value = proof.value as { payload_token?: unknown; ton_proof_payload?: unknown };
  return value.payload_token === value.ton_proof_payload
    ? bindingClaims(value.payload_token, hostname)?.n ?? null : null;
}
export function recoverSignedBindingProof(raw: unknown, hostname: string): PreparedWalletProof | null {
  const sdk = raw as { account?: { chain?: unknown }; connectItems?: { tonProof?: { proof?: { payload?: unknown } } } } | null;
  const token = sdk?.connectItems?.tonProof?.proof?.payload;
  if (sdk?.account?.chain !== "-239" || typeof token !== "string") return null;
  const claims = bindingClaims(token, hostname);
  if (!claims) return null;
  return { adapterId: "tonconnect", value: {
    domain: hostname.toLowerCase().replace(/\.$/, ""),
    expires_at: new Date(claims.e * 1000).toISOString(),
    ton_proof_payload: token, payload_token: token,
  } };
}
