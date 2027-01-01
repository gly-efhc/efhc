import { ApiError, apiRequest } from "../lib/api";
import { newIdempotencyKey } from "../lib/idempotency";
import {
  SHOPFRONT_ACCESS_KEY_PATH,
  SHOPFRONT_BOOTSTRAP_PATH,
  SHOPFRONT_CATALOG_PATH,
  SHOPFRONT_CREATE_INTENT_PATH,
  SHOPFRONT_INTENT_STATUS_PATH,
  SHOPFRONT_PROFILE_PATH,
  type BrowserShopBootstrapResponse,
  type BrowserShopCatalogItem,
  type BrowserShopCreateIntentRequest,
  type BrowserShopProfileResponse,
  type BrowserShopCreateIntentResponse,
  type PaymentIntentStatusResponse,
  type ShopfrontAccessResponse,
} from "../lib/api/generated/economicUserSeams";
import {
  ensureBrowserShopCreateIntentRequest,
  parseBrowserShopBootstrapResponse,
  parseBrowserShopCatalogResponse,
  parseBrowserShopCreateIntentResponse,
  parseBrowserShopProfileResponse,
  parsePaymentIntentStatusResponse,
  parseShopfrontAccessResponse,
} from "../lib/api/generated/economicUserSeamValidators";
import type { TonProofPayloadResponse } from "./tonConnect.service";
import type { DbId } from "../types/db-id";


export async function createBrowserShopAccessKey(): Promise<
  ShopfrontAccessResponse
> {
  const raw = await apiRequest<unknown>(
    SHOPFRONT_ACCESS_KEY_PATH,
    "POST",
    { idempotencyKey: newIdempotencyKey() },
  );
  return parseShopfrontAccessResponse(raw);
}

function shopScopeOptions(token: string) {
  return token ? { headers: { "X-EFHC-Handoff": token }, shopScope: true } : {};
}

export async function requestShopWalletProof(token: string): Promise<TonProofPayloadResponse> {
  const raw = await apiRequest<TonProofPayloadResponse>("/shopfront/wallet-proof", "POST", {
    ...shopScopeOptions(token), idempotencyKey: newIdempotencyKey(),
  });
  if (!raw?.ton_proof_payload || !raw.payload_token || !raw.domain || !raw.expires_at) throw new Error("SHOP_WALLET_PROOF_INVALID");
  return raw;
}

export async function bindShopPaymentWallet(token: string, body: Record<string, unknown>): Promise<{ wallet_address: string }> {
  const raw = await apiRequest<{ wallet_address: string }>("/shopfront/wallet-bind", "POST", {
    ...shopScopeOptions(token), body, idempotencyKey: newIdempotencyKey(),
  });
  if (!raw?.wallet_address) throw new Error("SHOP_WALLET_BINDING_INVALID");
  return raw;
}

export type BrowserShopSession = { token: string; global_id: string; expires_at: string };
const sessionExchanges = new Map<string, Promise<BrowserShopSession>>();

export function exchangeBrowserShopSession(handoff: string): Promise<BrowserShopSession> {
  // React StrictMode and same-URL navigation share one exchange in flight.
  // The backend consumes the challenge once; no automatic exchange replay.
  const pending = sessionExchanges.get(handoff);
  if (pending) return pending;
  const flight = apiRequest<unknown>("/shopfront/session/exchange", "POST", { ...shopScopeOptions(handoff), idempotencyKey: newIdempotencyKey() })
    .then(raw => {
      if (!raw || typeof raw !== "object") throw new Error("SHOP_SESSION_INVALID");
      const row = raw as Record<string, unknown>;
      if (typeof row.token !== "string" || !row.token || typeof row.global_id !== "string" ||
          !/^\d{10}$/.test(row.global_id) || typeof row.expires_at !== "string" ||
          !Number.isFinite(Date.parse(row.expires_at)) || Date.parse(row.expires_at) <= Date.now()) {
        throw new Error("SHOP_SESSION_INVALID");
      }
      const result: BrowserShopSession = { token: row.token, global_id: row.global_id, expires_at: row.expires_at };
      return result;
    });
  sessionExchanges.set(handoff, flight);
  const clear = () => { if (sessionExchanges.get(handoff) === flight) sessionExchanges.delete(handoff); };
  void flight.then(clear, clear);
  return flight;
}

export async function selectBrowserShopPrimaryWallet(token: string, walletId: DbId): Promise<void> {
  await apiRequest<void>("/shopfront/primary-wallet", "POST", {
    ...shopScopeOptions(token), idempotencyKey: newIdempotencyKey(), body: { wallet_id: walletId },
  });
}

export async function getBrowserShopBootstrap(
  token: string,
): Promise<BrowserShopBootstrapResponse> {
  const raw = await apiRequest<unknown>(
    SHOPFRONT_BOOTSTRAP_PATH,
    "GET",
    shopScopeOptions(token),
  );
  return parseBrowserShopBootstrapResponse(raw);
}

export async function getBrowserShopCatalog(token = ""): Promise<
  BrowserShopCatalogItem[]
> {
  const raw = await apiRequest<unknown>(SHOPFRONT_CATALOG_PATH, "GET", shopScopeOptions(token));
  return parseBrowserShopCatalogResponse(raw).items || [];
}

export async function getBrowserShopProfile(
  token: string,
): Promise<BrowserShopProfileResponse> {
  const raw = await apiRequest<unknown>(
    SHOPFRONT_PROFILE_PATH,
    "GET",
    shopScopeOptions(token),
  );
  return parseBrowserShopProfileResponse(raw);
}

export async function getBrowserShopIntentStatus(args: {
  token: string;
  intentId: DbId;
}): Promise<PaymentIntentStatusResponse> {
  const query = new URLSearchParams({
    intent_id: String(args.intentId),
  });
  const raw = await apiRequest<unknown>(
    `${SHOPFRONT_INTENT_STATUS_PATH}?${query.toString()}`,
    "GET",
    shopScopeOptions(args.token),
  );
  return parsePaymentIntentStatusResponse(raw);
}

export async function createBrowserShopIntent(
  request: BrowserShopCreateIntentRequest,
): Promise<BrowserShopCreateIntentResponse> {
  const body = ensureBrowserShopCreateIntentRequest(request);
  const raw = await apiRequest<unknown>(
    SHOPFRONT_CREATE_INTENT_PATH,
    "POST",
    { ...shopScopeOptions(String(body.token || "")), idempotencyKey: body.client_nonce || newIdempotencyKey(), body },
  );
  return parseBrowserShopCreateIntentResponse(raw);
}

export type BrowserShopEfhcPurchaseRequest = {
  sku: string;
  quantity: 1;
  idempotencyKey: string;
  delivery_wallet?: string | null;
};

export type BrowserShopEfhcPurchaseResponse = {
  ok?: boolean;
  order_id?: DbId | null;
  sku?: string;
  idempotency_key?: string;
  delivery_wallet?: string | null;
};

export async function purchaseBrowserShopWithEfhc(
  request: BrowserShopEfhcPurchaseRequest,
  token = "",
): Promise<BrowserShopEfhcPurchaseResponse> {
  return await apiRequest<BrowserShopEfhcPurchaseResponse>(
    token ? "/shopfront/purchase-efhc" : "/shop/purchase-efhc",
    "POST",
    {
      ...shopScopeOptions(token),
      idempotencyKey: request.idempotencyKey,
      body: {
        sku: request.sku,
        quantity: request.quantity,
        ...(token ? { delivery_wallet: request.delivery_wallet ?? null } : {}),
      },
    },
  );
}


export async function abortBrowserShopIntent(
  token: string, intentId: DbId, walletOutcome: "client_not_dispatched" | "user_rejected",
): Promise<void> {
  const result = await apiRequest<{ok: boolean; intent_id: DbId; status: string}>(
    "/shopfront/intent-abort", "POST", {
      ...shopScopeOptions(token), idempotencyKey: newIdempotencyKey(),
      body: { intent_id: intentId, wallet_outcome: walletOutcome },
    },
  );
  if (result?.ok !== true || result.status !== "CANCELED" || result.intent_id !== intentId) {
    throw new Error("SHOP_ABORT_RESPONSE_INVALID");
  }
}


// This signal can only wake a read-and-verify pass. It cannot create,
// transfer, confirm or retry a wallet payment.
export async function notifyBrowserShopSubmitted(
  token: string,
  intentId: DbId,
  isCurrent: () => boolean,
  afterCheck: () => void,
): Promise<void> {
  for (const delay of [0, 6_000, 12_000, 24_000]) {
    if (delay) await new Promise<void>(resolve => setTimeout(resolve, delay));
    if (!isCurrent()) return;
    try {
      const result = await apiRequest<{ intent_id: DbId; state: "pending" | "terminal" }>(
        "/shopfront/intent-submitted", "POST", {
          ...shopScopeOptions(token), idempotencyKey: newIdempotencyKey(),
          body: { intent_id: intentId, submitted: true },
          beforeSend: isCurrent,
        },
      );
      if (!isCurrent()) return;
      afterCheck();
      if (result?.intent_id !== intentId || result.state !== "pending") return;
    } catch (error) {
      if (!isCurrent() || error instanceof ApiError &&
          [400, 401, 403, 404, 409, 422].includes(error.status)) return;
      // A bounded retry can only verify the same intent. The scheduled
      // Watcher owns recovery if the network remains unavailable.
    }
  }
}
