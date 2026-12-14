import { apiRequest } from "./api";
import { z } from "zod";
import { getAuthSessionRevision, getAuthAuthorizationHeader } from "./auth-session";
import { assertFreshTonProofChallenge } from "./ton/ton-proof-challenge";
import { requireGenesisWalletNetwork } from "./ton/testnet-guard";
import {
  type AuthSessionContext,
  type AuthSessionCredential,
} from "./auth-session";
import {
  acceptIssuedAuthSession,
  fetchAuthSessionContext,
  revokeAuthSession,
} from "./auth-session-client";
import {
  clearReferralStartParam,
  clearReferralStartParamAfterFinalError,
  readReferralStartParamForLogin,
} from "./referral-start-param";

const loginChallengeSchema = z.object({
  challenge_id: z.string().uuid(),
  payload: z.string().min(32).max(128),
  expires_at: z.string(),
  domain: z.string(),
});
export type TonAccountLoginChallenge = z.infer<typeof loginChallengeSchema>;

export async function requestTonAccountLoginChallenge(): Promise<TonAccountLoginChallenge> {
  const challenge = loginChallengeSchema.parse(await apiRequest<unknown>("/auth/ton/challenge", "POST"));
  assertFreshTonProofChallenge({
    ton_proof_payload: challenge.payload,
    payload_token: challenge.challenge_id,
    expires_at: challenge.expires_at,
    domain: challenge.domain,
  }, window.location.hostname);
  return challenge;
}

export function buildTonAccountLoginProof(wallet: unknown, challenge: TonAccountLoginChallenge): Record<string, unknown> | null {
  const candidate = wallet as {
    account?: { address?: string; publicKey?: string; chain?: string; walletStateInit?: string };
    connectItems?: { tonProof?: { proof?: { timestamp?: number; domain?: { lengthBytes?: number; value?: string }; signature?: string; payload?: string } } };
  } | null;
  const account = candidate?.account;
  const proof = candidate?.connectItems?.tonProof?.proof;
  if (!account?.address || !account.publicKey || !account.walletStateInit || !proof
    || proof.payload !== challenge.payload || Date.parse(challenge.expires_at) <= Date.now()) return null;
  requireGenesisWalletNetwork(account.chain);
  return {
    challenge_id: challenge.challenge_id,
    ton_wallet_id: account.address,
    network: account.chain,
    public_key: account.publicKey,
    proof: {
      timestamp: proof.timestamp, domain: proof.domain, signature: proof.signature,
      payload: proof.payload, state_init: account.walletStateInit,
    },
  };
}

export type TonProofLoginResponse = {
  verified: true;
  challenge_id: string;
  provider: "ton";
  ton_wallet_id: string;
  network: "mainnet" | "testnet";
  verified_at: string;
  global_id: string;
  account_outcome:
    | "existing_identity"
    | "existing_binding"
    | "registered";
  session: AuthSessionCredential;
};

function withReferralStartParam(
  proofRequest: unknown,
  referralStartParam: string | null,
): unknown {
  if (referralStartParam === null) return proofRequest;
  if (
    !proofRequest
    || typeof proofRequest !== "object"
    || Array.isArray(proofRequest)
  ) {
    throw new Error("TON_PROOF_REQUEST_INVALID");
  }
  return {
    ...(proofRequest as Record<string, unknown>),
    referral_start_param: referralStartParam,
  };
}

export async function completeTonProofLogin(
  proofRequest: unknown,
  username?: string,
): Promise<TonProofLoginResponse> {
  const actor = getAuthAuthorizationHeader();
  const revision = getAuthSessionRevision();
  const stillCurrent = () => getAuthAuthorizationHeader() === actor && getAuthSessionRevision() === revision;
  try {
    const referralStartParam = readReferralStartParamForLogin();
    const body = withReferralStartParam(
      username === undefined ? proofRequest : { ...(proofRequest as Record<string, unknown>), username },
      referralStartParam,
    );
    const result = await apiRequest<TonProofLoginResponse>(
      "/auth/ton/proof",
      "POST",
      { body, beforeSend: stillCurrent },
    );
    if (!stillCurrent()) throw new Error("AUTH_SESSION_REPLACED");
    acceptIssuedAuthSession(result);
    clearReferralStartParam();
    return result;
  } catch (error) {
    clearReferralStartParamAfterFinalError(error);
    throw error;
  }
}

export async function loadAuthSessionContext():
  Promise<AuthSessionContext> {
  return await fetchAuthSessionContext();
}

export async function logoutAuthSession(): Promise<void> {
  await revokeAuthSession();
}
