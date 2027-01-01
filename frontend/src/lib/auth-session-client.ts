import {
  clearAuthSession,
  getAuthAuthorizationHeader,
  storeAuthSession,
  validateAuthSessionContext,
  type AuthSessionContext,
  type AuthSessionCredential,
} from "./auth-session";
import {
  requestAuthLogout,
  requestAuthSessionContext,
} from "../services/authSession.service";
import {recordResolvedDisplayOwner} from "./displayOwner";
import {parseGlobalId} from "../types/identity";

export type SessionIssuingResult = {
  session: AuthSessionCredential;
  global_id?: string;
};

export function acceptIssuedAuthSession(
  result: SessionIssuingResult,
): void {
  const owner = result.global_id ? parseGlobalId(result.global_id) : null;
  storeAuthSession(result.session);
  if(owner)recordResolvedDisplayOwner(owner);
}

export type AuthSessionExpectation = Readonly<{ provider: string; global_id: string }>;

export async function fetchAuthSessionContext(
  expected?: AuthSessionExpectation,
): Promise<AuthSessionContext> {
  const authorization = getAuthAuthorizationHeader();
  const result = await requestAuthSessionContext();
  if (authorization !== getAuthAuthorizationHeader()) throw new Error("AUTH_SESSION_REPLACED");
  const context=validateAuthSessionContext(result);
  if (expected && (context.provider !== expected.provider || context.global_id !== expected.global_id)) {
    throw new Error("AUTH_SESSION_CONTEXT_MISMATCH");
  }
  recordResolvedDisplayOwner(context.global_id, context.provider);
  return context;
}

export async function revokeAuthSession(): Promise<void> {
  try {
    await requestAuthLogout();
  } finally {
    clearAuthSession();
  }
}
