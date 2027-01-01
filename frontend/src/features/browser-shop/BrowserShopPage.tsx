import { publishShopBalanceSignal } from "../../lib/shopBalanceSignal";
import { displayCoinSymbol } from "../../lib/coinDisplay";
import { publicRecipientAddress } from "../../lib/ton/publicRecipientAddress";
import { shortWalletAddress } from "../../lib/wallet-provider/walletPresentation";
import { paymentNotice } from "./paymentNotice";
import { publicRuntimeValue } from "../../lib/public-runtime";
import React, { useContext, useEffect, useMemo, useRef, useState } from "react";
import { LayoutContext } from "../../components/Layout";
import { appendShopPresentationLocale } from "../../lib/portal/shopPresentationLocale";
import { ShopPresentationLocale } from "../../components/ShopLayout";
import { useRouter } from "next/router";
import { Button } from "../../components/ui/Button";
import { LoadingIndicator } from "../../components/ui/LoadingIndicator";
import { WalletAddressVerification } from "../../components/profile/wallet/WalletAddressVerification";
import { useT } from "../../hooks/useT";
import { useSnapshot } from "../../hooks/useSnapshot";
import { useCurrentAccountBalances } from "../../hooks/useCurrentAccountBalances";
import {
  useBrowserShopAccessKey,
  useBrowserShopBootstrap,
  useBrowserShopCatalog,
  useBrowserShopCreateIntent,
  useBrowserShopEfhcPurchase,
  useBrowserShopIntentStatus,
  useLatestShopPurchase,
  useBrowserShopProfile,
} from "../../queries/useBrowserShop";
import { recordTonConnectReceipt } from "../../lib/wallet-provider/tonConnectReceipt";
import { OFFICIAL_WALLET_ROOT_ID } from "../../lib/wallet-provider/officialOverlay";
import { normalizeTonConnectTx } from "./browserShopTonTx";
import { BrowserShopPreSignChecklist } from "./BrowserShopPreSignChecklist";
import { useShopPrepayment } from "./useShopPrepayment";
import type { PrepareSelection } from "../../services/browserShopPrepayment.service";
import { buildUsdtTransferPlanFromBrowserShopIntent } from "../../lib/ton/browser-shop-intent";
import { USDT_JETTON_MASTER_ADDRESS } from "../../lib/ton/constants";
import type { TonProofPayloadResponse } from "../../services/tonConnect.service";
import { TonConnectNotDispatchedError, proofEnvelope } from "../../lib/tonconnect";
import { buildJettonTransferTonConnectTx, resolveSenderJettonWallet } from "../../lib/ton/jetton-transfer-builder";
import { GENESIS_JSON_RPC_ENDPOINT, requireGenesisJsonRpcEndpoint, requireGenesisWalletNetwork } from "../../lib/ton/testnet-guard";
import type {
  BrowserShopCatalogItem,
  BrowserShopProfileOrder,
  BrowserShopProfileResponse,
  PaymentIntentStatusResponse,
} from "../../lib/api/generated/economicUserSeams";
import type { DbId } from "../../types/db-id";
import { dbIdSchema } from "../../lib/api/db-id";
import {
  useWalletProvider,
  useWalletSessionScope,
  subscribeTonConnectConnectionEnd,
  WalletAdapterUnavailableError, WalletUserRejectedError,
  type WalletTransactionPhase,
  type WalletView,
} from "../../lib/wallet-provider";
import { useAuthState } from "../../hooks/auth/useAuthState";
import { newIdempotencyKey } from "../../lib/idempotency";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../../lib/auth-session";
import { isDemoBackendMode, isDemoGuestSession } from "../../demo/session";
import { ApiError } from "../../lib/api";
import { abortBrowserShopIntent, exchangeBrowserShopSession, requestShopWalletProof, bindShopPaymentWallet, notifyBrowserShopSubmitted, type BrowserShopSession } from "../../services/browserShop.service";
import { sameTonAddress, matchPrimaryWalletTransport } from "../../lib/wallet-provider/primaryWalletRouting";

const TOKEN_KEY = "efhc.browserShop.token.v1"; // legacy, removed from storage
const SCOPE_TOKEN_KEY = "efhc.browserShop.scoped-session";
const SKU_KEY = "efhc.browserShop.sku.v1";
const METHOD_KEY = "efhc.browserShop.method.v1";
const UNSIGNED_REVIEW_KEY = "efhc.browserShop.unsigned-review";
const UNSIGNED_REVIEW_TTL_MS = 15 * 60 * 1000;
const VIP_NUMBER_PAGE = 100;
const ORDERS_PAGE = 20;
const VIP_0000_IMAGE = "/assets/efhc/efhc_vip_nft_0000.jpg";

type PayMethod = "TON" | "USDT" | "EFHC";
// A storefront currency choice is made only by this document’s currency control.
let documentCurrencyChoice: PayMethod | null = null;
function validPayMethod(value: string | null): PayMethod | null {
  return value === "TON" || value === "USDT" || value === "EFHC" ? value : null;
}
function storedCurrencyChoice(): { method: PayMethod; returning: boolean } | null {
  const [kind, rawMethod, continuation] = safeSessionRead(METHOD_KEY).split(":");
  const method = kind === "chosen" ? validPayMethod(rawMethod ?? null) : null;
  return method ? { method, returning: continuation === "return" } : null;
}
function rememberCurrencyChoice(method: PayMethod, returning = false) {
  try { window.sessionStorage.setItem(METHOD_KEY, `chosen:${method}${returning ? ":return" : ""}`); }
  catch { /* Same-document choice still works with restricted storage. */ }
}
function rememberCurrencyReturn(method: PayMethod) {
  if (documentCurrencyChoice === method) rememberCurrencyChoice(method, true);
}
export type ShopPageView = "shop" | "orders" | "profile";
type VipMode = "any" | "selected";
type InitialContext = { token: string; handoff: string; sku: string; method: PayMethod };
type CheckoutSelection = {
  item: BrowserShopCatalogItem;
  method: PayMethod;
  vipMode?: VipMode;
  vipNumber?: string;
  customEfhcAmountD8?: string;
};
type PendingWalletScope = {
  token: string; owner: string; tab: ShopPageView;
  selection: CheckoutSelection | null; execute: boolean; deliveryWalletAddress: string;
  initialAddress: string; sawDisconnect: boolean; sawModalOpened: boolean; opening: boolean; expiresAt: number;
  desiredAddress: string; proof: TonProofPayloadResponse | null; binding: boolean;
};
// Opt-in for a compatible server only; existing builds keep the current checkout.
const SHOP_PREPAYMENT_ENABLED = process.env.NEXT_PUBLIC_EFHC_SHOP_PREPAYMENT === "1";
function prepareSelection(selection: CheckoutSelection): PrepareSelection {
  return {
    sku: selection.item.sku, method: selection.method, quantity: 1,
    custom_efhc_amount_d8: isCustomEfhcPackage(selection.item) ? selection.customEfhcAmountD8 || null : null,
  };
}

type PaymentUiState = "idle" | "pending" | "checking" | "done" | "error";

const FIXED_EFHC_PACKAGE_AMOUNTS = ["10", "50", "100", "150", "200", "250", "300", "350", "500", "750", "1000", "1500", "2000", "2500", "3000"] as const;
const FIXED_EFHC_PACKAGE_SKU_SET = new Set<string>(FIXED_EFHC_PACKAGE_AMOUNTS.map((amount) => `EFHC_PACKAGE_${amount}`));
const CUSTOM_EFHC_PACKAGE_SKU = "EFHC_PACKAGE_CUSTOM";
const LEGACY_VIP_PAYMENT_SKUS = new Set(["VIP_NFT_TON", "VIP_NFT_USDT", "VIP_NFT_EFHC"]);

function safeSessionRead(key: string): string {
  if (typeof window === "undefined") return "";
  try { return window.sessionStorage.getItem(key) || ""; } catch { return ""; }
}

function readScopedShopSession(): BrowserShopSession | null {
  try {
    const raw = safeSessionRead(SCOPE_TOKEN_KEY);
    if (!raw) return null;
    const item = JSON.parse(raw) as BrowserShopSession;
    if (!item?.token || !/^\d{10}$/.test(item.global_id) || !Number.isFinite(Date.parse(item.expires_at)) ||
        Date.parse(item.expires_at) <= Date.now()) return null;
    return item;
  } catch { return null; }
}
function readInitialContext(): InitialContext {
  if (typeof window === "undefined") return { token: "", handoff: "", sku: "", method: "TON" };
  const params = new URLSearchParams(window.location.search);
  const fragment = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const requestedMethod = validPayMethod(params.get("method"));
  const handoff = fragment.get("token") || params.get("token") || "";
  const savedChoice = storedCurrencyChoice();
  const navigation = window.performance?.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
  const returnNavigation = navigation?.type === "reload" || navigation?.type === "back_forward";
  // A naked technical method query is not a customer currency choice. Only
  // same-document navigation or a matching explicit in-tab choice on reload,
  // Back/Forward or a signed checkout return may restore another currency.
  const matchingChoice = requestedMethod && savedChoice?.method === requestedMethod ? savedChoice : null;
  const choice = handoff
    ? matchingChoice?.returning ? matchingChoice.method : null
    : documentCurrencyChoice || ((returnNavigation || matchingChoice?.returning) && matchingChoice ? matchingChoice.method : null);
  documentCurrencyChoice = choice;
  if (savedChoice?.returning) {
    // A return authorization is one-shot, not a preference for future fresh entries.
    if (choice) rememberCurrencyChoice(choice);
    else { try { window.sessionStorage.removeItem(METHOD_KEY); } catch { /* No-op. */ } }
  }
  return {
    token: handoff ? "" : readScopedShopSession()?.token || "",
    handoff,
    sku: safeShopSku(params.get("sku") || safeSessionRead(SKU_KEY)),
    method: choice || "TON",
  };
}

type UnsignedShopReview = {
  owner: string; sku: string; method: PayMethod; expiresAt: number;
  vipMode?: VipMode; vipNumber?: string; customAmount?: string; deliveryAddress?: string;
  payerAddress?: string;
  scopeRevision?: string;
};

// A review is presentation only. Never store a payment command, signed
// transaction, payer secret or handoff credential in this recovery record.
function readUnsignedShopReview(owner: string): UnsignedShopReview | null {
  try {
    const raw = safeSessionRead(UNSIGNED_REVIEW_KEY);
    if (!raw) return null;
    const draft = JSON.parse(raw) as UnsignedShopReview;
    const now = Date.now();
    if (draft.owner !== owner || safeShopSku(draft.sku) !== draft.sku ||
        !validPayMethod(draft.method) || draft.method === "EFHC" ||
        !Number.isFinite(draft.expiresAt) || draft.expiresAt <= now ||
        draft.expiresAt > now + UNSIGNED_REVIEW_TTL_MS ||
        (draft.vipMode !== undefined && draft.vipMode !== "any" && draft.vipMode !== "selected") ||
        (draft.deliveryAddress !== undefined && typeof draft.deliveryAddress !== "string") ||
        (draft.payerAddress !== undefined && (typeof draft.payerAddress !== "string" || !publicRecipientAddress(draft.payerAddress))) ||
        (draft.scopeRevision !== undefined && !/^[a-f0-9]{64}$/.test(draft.scopeRevision)) ||
        (draft.customAmount !== undefined && typeof draft.customAmount !== "string")) return null;
    return draft;
  } catch { return null; }
}
function rememberUnsignedShopReview(owner: string, selection: CheckoutSelection,
  deliveryAddress: string, expiresAt: number, desiredPayerAddress = "", scopeRevision = ""): boolean {
  const now = Date.now();
  if (!/^\d{10}$/.test(owner) || !Number.isFinite(expiresAt) || expiresAt <= now || expiresAt > now + UNSIGNED_REVIEW_TTL_MS) return false;
  const payerAddress = desiredPayerAddress ? publicRecipientAddress(desiredPayerAddress) : null;
  if (desiredPayerAddress && !payerAddress) return false;
  if (scopeRevision && !/^[a-f0-9]{64}$/.test(scopeRevision)) return false;
  try {
    const draft: UnsignedShopReview = {
      owner, sku: selection.item.sku, method: selection.method, expiresAt,
      vipMode: selection.vipMode, vipNumber: selection.vipNumber,
      customAmount: selection.customEfhcAmountD8,
      deliveryAddress: itemType(selection.item) !== "EFHC_PACKAGE" ? deliveryAddress : undefined,
      ...(payerAddress ? {payerAddress} : {}),
      ...(scopeRevision ? {scopeRevision} : {}),
    };
    window.sessionStorage.setItem(UNSIGNED_REVIEW_KEY, JSON.stringify(draft));
    return true;
  } catch { return false; /* Never promise a durable checkpoint if storage failed. */ }
}
function discardUnsignedShopReview(owner: string) {
  try {
    const raw = safeSessionRead(UNSIGNED_REVIEW_KEY);
    if (raw && JSON.parse(raw).owner === owner) window.sessionStorage.removeItem(UNSIGNED_REVIEW_KEY);
  } catch { /* Review cannot authorize any operation. */ }
}

function rememberCheckout(token: string, sku: string, method: PayMethod) {
  if (typeof window === "undefined") return;
  try {
    // Never persist or forward the original HUB exchange credential.
    void token;
    window.sessionStorage.removeItem(TOKEN_KEY);
    if (sku) window.sessionStorage.setItem(SKU_KEY, sku);
    else window.sessionStorage.removeItem(SKU_KEY);
  } catch {
    // Browser privacy modes may deny storage.
  }
  const url = new URL(window.location.href);
  url.searchParams.delete("token");
  const fragment = new URLSearchParams(url.hash.replace(/^#/, ""));
  fragment.delete("token");
  url.hash = fragment.toString() ? `#${fragment.toString()}` : "";
  if (sku) url.searchParams.set("sku", sku);
  else url.searchParams.delete("sku");
  url.searchParams.set("method", method);
  // Keep Next.js history metadata intact when removing a checkout credential.
  // The URL cleanup must not replace the router's own navigation state.
  if (url.href !== window.location.href) {
    window.history.replaceState(window.history.state, "", url.href);
  }
}

function checkoutReturnUrl(rawUrl: string, sku: string, method: PayMethod): string {
  const url = new URL(rawUrl, typeof window === "undefined" ? "https://efhc.invalid" : window.location.href);
  const fragment = new URLSearchParams(url.hash.replace(/^#/, ""));
  const accessToken = fragment.get("token") || url.searchParams.get("token");
  url.searchParams.delete("token");
  if (accessToken) fragment.set("token", accessToken);
  url.hash = fragment.toString() ? `#${fragment.toString()}` : "";
  if (sku) url.searchParams.set("sku", sku);
  url.searchParams.set("method", method);
  return url.toString();
}

function openExternal(url: string) {
  if (typeof window === "undefined") return;
  const tg = (globalThis as any)?.Telegram?.WebApp;
  if (typeof tg?.openLink === "function") { tg.openLink(url); return; }
  window.open(url, "_blank", "noopener,noreferrer");
}

function itemType(item: BrowserShopCatalogItem): string {
  return String(item.item_type || "").trim().toUpperCase();
}
function isVipAnyItem(item: BrowserShopCatalogItem): boolean { return itemType(item) === "NFT_VIP"; }
function isVipSelectedPriceItem(item: BrowserShopCatalogItem): boolean { return itemType(item) === "NFT_VIP_SELECTED_PRICE"; }
function isVipNumberItem(item: BrowserShopCatalogItem): boolean { return itemType(item) === "NFT_VIP_NUMBER"; }
function isPublished(item: BrowserShopCatalogItem): boolean {
  return !["draft", "hidden", "archived", "inactive", "sold"].includes(String(item.status || "live").trim().toLowerCase());
}
function vipNumberFromItem(item: BrowserShopCatalogItem): string {
  for (const candidate of [item.sku, item.title]) {
    const match = String(candidate || "").match(/(?:^|[_#\s-])(\d{4})$/);
    if (match && match[1] !== "0000") return match[1];
  }
  return "";
}
function fixedEfhcPackageSlot(item: BrowserShopCatalogItem): string | null {
  const sku = String(item.sku || "").trim().toUpperCase();
  // Matching only a legacy quantity can substitute an unrelated sold item.
  return itemType(item) === "EFHC_PACKAGE" && FIXED_EFHC_PACKAGE_SKU_SET.has(sku)
    ? sku.replace(/^EFHC_PACKAGE_/, "") : null;
}
function isCustomEfhcPackage(item: BrowserShopCatalogItem): boolean {
  return itemType(item) === "EFHC_PACKAGE" && String(item.sku || "").trim().toUpperCase() === CUSTOM_EFHC_PACKAGE_SKU;
}
function isShopNumberSku(sku: string): boolean {
  return /^EFHC_VIP_NFT(?:_ANY)?_NUMBER_(?!0000)[0-9]{4}$/.test(sku);
}
function isCanonicalFixedEfhcPackage(item: BrowserShopCatalogItem): boolean {
  const sku = String(item.sku || "").trim().toUpperCase();
  if (itemType(item) === "EFHC_PACKAGE") return isCustomEfhcPackage(item) || Boolean(fixedEfhcPackageSlot(item));
  if (isVipAnyItem(item)) return sku === "EFHC_VIP_NFT_ANY" || sku === "EFHC_VIP_NFT";
  if (isVipSelectedPriceItem(item)) return sku === "EFHC_VIP_NFT_ANY_SELECTED_PRICE" || sku === "EFHC_VIP_NFT_SELECTED_PRICE";
  if (isVipNumberItem(item)) return isShopNumberSku(sku);
  return false;
}
function isCanonicalCheckout(selection: CheckoutSelection): boolean {
  if (!isPublished(selection.item) || !isCanonicalFixedEfhcPackage(selection.item) || isVipSelectedPriceItem(selection.item)) return false;
  if (isVipNumberItem(selection.item)) {
    return selection.vipMode === "selected" && selection.vipNumber === vipNumberFromItem(selection.item);
  }
  return selection.vipMode !== "selected";
}
function safeShopSku(value: string): string {
  const sku = value.trim().toUpperCase();
  return FIXED_EFHC_PACKAGE_SKU_SET.has(sku) || sku === CUSTOM_EFHC_PACKAGE_SKU ||
    (sku === "EFHC_VIP_NFT_ANY" || sku === "EFHC_VIP_NFT") || isShopNumberSku(sku) ? sku : "";
}
type InternalPurchaseAttempt = { sku: string; idempotencyKey: string };
const PAID_SHOP_ORDER_STATES = new Set(["PAID_AUTO", "PAID_PENDING_MANUAL", "APPROVED", "FULFILLED"]);
function getStoredInternalPurchaseAttempt(owner: string): InternalPurchaseAttempt | null {
  try {
    const previous = JSON.parse(window.sessionStorage.getItem("efhc.browserShop.internal-attempt:" + owner) || "null");
    return previous && typeof previous.sku === "string" && typeof previous.idempotencyKey === "string"
      && previous.idempotencyKey ? { sku: previous.sku, idempotencyKey: previous.idempotencyKey } : null;
  } catch { return null; }
}
function findPaidInternalPurchase(profile: BrowserShopProfileResponse | null | undefined, owner: string, attempt: InternalPurchaseAttempt): string {
  if (!profile || profile.global_id !== owner) return "";
  const matching = profile.orders.filter(order =>
    order.global_id === owner && order.sku === attempt.sku && order.idempotency_key === attempt.idempotencyKey &&
    order.payment_method === "EFHC" && PAID_SHOP_ORDER_STATES.has(order.status));
  return matching.length === 1 ? shopOrderIdFromUnknown({ order_id: matching[0].id }) : "";
}
function internalPurchaseAttempt(owner: string, sku: string): string | null {
  try {
    const storage = window.sessionStorage;
    const key = "efhc.browserShop.internal-attempt:" + owner;
    const raw = storage.getItem(key);
    if (raw) {
      const previous = JSON.parse(raw);
      return previous.sku === sku && typeof previous.idempotencyKey === "string"
        && previous.idempotencyKey ? previous.idempotencyKey : null;
    }
    const idempotencyKey = newIdempotencyKey();
    storage.setItem(key, JSON.stringify({ sku, idempotencyKey }));
    return idempotencyKey;
  } catch { return null; }
}
function clearInternalPurchaseAttempt(owner: string, sku: string, idempotencyKey: string): void {
  try {
    const storage = window.sessionStorage;
    const key = "efhc.browserShop.internal-attempt:" + owner;
    const previous = JSON.parse(storage.getItem(key) || "null");
    if (previous?.sku === sku && previous.idempotencyKey === idempotencyKey) storage.removeItem(key);
  } catch { /* keep the marker to avoid a second debit */ }
}
// Persist only an official, explicit wallet refusal, scoped to the exact
// beneficiary and issued intent. No receipt, credential or generic error.
const explicitShopRejections = new Set<string>();
function explicitShopRejectionKey(owner: string, intentId: DbId): string {
  return "efhc.browserShop.refused:" + owner + ":" + intentId;
}
function rememberExplicitShopRejection(owner: string, intentId: DbId): void {
  const key = explicitShopRejectionKey(owner, intentId);
  explicitShopRejections.add(key);
  try { window.sessionStorage.setItem(key, "1"); } catch { /* same-document fallback */ }
}
function hasExplicitShopRejection(owner: string, intentId: DbId): boolean {
  const key = explicitShopRejectionKey(owner, intentId);
  if (explicitShopRejections.has(key)) return true;
  try { return window.sessionStorage.getItem(key) === "1"; } catch { return false; }
}
function clearExplicitShopRejection(owner: string, intentId: DbId): void {
  const key = explicitShopRejectionKey(owner, intentId);
  explicitShopRejections.delete(key);
  try { window.sessionStorage.removeItem(key); } catch { /* no-op */ }
}
function normalizedCustomEfhcWhole(value: unknown): string | null {
  const raw = String(value ?? "").trim();
  if (!/^\d+$/.test(raw)) return null;
  const whole = raw.replace(/^0+(?=\d)/, "");
  try { return BigInt(whole) > 0n ? whole : null; } catch { return null; }
}
function customEfhcAmountD8(value: unknown): string | null {
  const whole = normalizedCustomEfhcWhole(value);
  return whole ? `${whole}.00000000` : null;
}
function multiplyD2ByWhole(rate: unknown, amount: unknown): string | null {
  const rateText = String(rate ?? "").trim().replace(",", ".");
  const amountText = normalizedCustomEfhcWhole(amount);
  const match = rateText.match(/^(\d+)(?:\.(\d{1,2}))?$/);
  if (!match || !amountText) return null;
  try {
    const cents = BigInt(match[1]) * 100n + BigInt((match[2] || "").padEnd(2, "0"));
    if (cents <= 0n) return null;
    const total = cents * BigInt(amountText);
    return `${total / 100n}.${String(total % 100n).padStart(2, "0")}`;
  } catch { return null; }
}
function positiveFixedPoint(value: unknown, decimals: number): boolean {
  const text = String(value ?? "").trim().replace(",", ".");
  const match = text.match(new RegExp(`^(\\d+)(?:\\.(\\d{1,${decimals}}))?$`));
  if (!match) return false;
  const fraction = (match[2] || "").padEnd(decimals, "0");
  try { return BigInt(`${match[1]}${fraction}`) > 0n; } catch { return false; }
}
function methodAllowed(item: BrowserShopCatalogItem, method: PayMethod): boolean {
  if (method === "EFHC" && itemType(item) === "EFHC_PACKAGE") return false;
  const price = item.methods?.[method]?.price;
  return method === "EFHC" ? positiveFixedPoint(price, 8) : positiveFixedPoint(price, 2);
}
function methodLabel(method: PayMethod): string { return displayCoinSymbol(method); }
function priceLabel(item: BrowserShopCatalogItem, method: PayMethod): string {
  const price = String(item.methods?.[method]?.price || "").trim();
  return price ? `${methodLabel(method)} ${price}` : "—";
}
function priceAmountOnly(item: BrowserShopCatalogItem, method: PayMethod): string {
  return String(item.methods?.[method]?.price || "").trim() || "—";
}
// Display-only comparison uses the same decimal scale as the payable amount.
// No floating point, no implied former purchase price, no change to checkout.
function referencePriceAmount(item: BrowserShopCatalogItem, method: PayMethod): { amount: string; discount: string } | null {
  if (itemType(item) !== "EFHC_PACKAGE" || isCustomEfhcPackage(item) || !fixedEfhcPackageSlot(item)) return null;
  if (!isPublished(item) || !methodAllowed(item, method)) return null;
  const decimals = method === "EFHC" ? 8 : 2;
  const parse = (value: unknown): bigint | null => {
    if (typeof value !== "string") return null;
    const match = value.trim().match(new RegExp(`^(\\d+)(?:\\.(\\d{1,${decimals}}))?$`));
    if (!match) return null;
    try { return BigInt(`${match[1]}${(match[2] || "").padEnd(decimals, "0")}`); }
    catch { return null; }
  };
  const actual = parse(item.methods?.[method]?.price);
  const referenceText = item.methods?.[method]?.reference_price;
  const reference = parse(referenceText);
  return actual !== null && actual > 0n && reference !== null && reference > actual && referenceText
    ? { amount: referenceText.trim(), discount: (((reference - actual) * 100n + reference / 2n) / reference).toString() }
    : null;
}
function customRateLabel(item: BrowserShopCatalogItem, method: PayMethod): string {
  const rate = String(item.methods?.[method]?.price || "").trim();
  return rate ? `${methodLabel(method)} ${rate} / 1 EFHCm` : "—";
}
function customTotalLabel(item: BrowserShopCatalogItem, method: PayMethod, amountD8?: string): string {
  const amount = normalizedCustomEfhcWhole(String(amountD8 || "").split(".")[0]);
  const total = multiplyD2ByWhole(item.methods?.[method]?.price, amount);
  return total ? `${methodLabel(method)} ${total}` : "—";
}
function checkoutPriceLabel(selection: CheckoutSelection): string {
  return isCustomEfhcPackage(selection.item)
    ? customTotalLabel(selection.item, selection.method, selection.customEfhcAmountD8)
    : priceLabel(selection.item, selection.method);
}
function shopOrderIdFromUnknown(value: unknown): string {
  if (!value || typeof value !== "object") return "";
  const parsed = dbIdSchema.safeParse((value as Record<string, unknown>).order_id);
  return parsed.success ? parsed.data : "";
}
function isInsufficientEfhcFunds(error: unknown): boolean {
  if (!(error instanceof ApiError)) return false;
  return isProvenUnpaidInsufficientEfhc(error) ||
    ["INSUFFICIENT_EFHC_MAIN_BALANCE", "INSUFFICIENT_EFHC_BALANCE", "INSUFFICIENT_FUNDS"]
      .includes(String(error.code || "").trim().toUpperCase());
}

// Only the scoped Shop boundary's terminal rollback proof releases a marker.
// Timeouts, conflicts and 5xx remain fenced for the exact idempotent recovery.
function isProvenUnpaidInsufficientEfhc(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 422) return false;
  const payload = error.payload;
  return Boolean(payload && typeof payload === "object" &&
    (payload as Record<string, unknown>).error === "insufficient_efhc_balance");
}
function shopRequestErrorKey(error: unknown): string {
  if (!(error instanceof ApiError)) return "error.fallback_server";
  if (error.status === 401) return "error.fallback_auth";
  if (error.status === 403) return "error.fallback_permission";
  if (error.status === 404) return "error.fallback_not_found";
  if (error.status === 409) return "error.fallback_conflict";
  if (error.status === 400 || error.status === 422) return "error.fallback_validation";
  return "error.fallback_server";
}
function paymentUiState(status: PaymentIntentStatusResponse | null, creating: boolean): PaymentUiState {
  if (creating) return "pending";
  if (!status) return "idle";
  const raw = String(status.status || "").trim().toUpperCase();
  const product = String(status.flow_truth?.product_state || "").trim();
  if (raw === "CONFIRMED" || product === "terminal_success") return "done";
  if (["EXPIRED", "CANCELED", "FAILED"].includes(raw) || ["terminal_failed", "expired"].includes(product)) return "error";
  return "checking";
}
function formatRemaining(expiresAt: string, nowMs: number): string {
  const expiryMs = Date.parse(expiresAt);
  if (!Number.isFinite(expiryMs)) return "—";
  const seconds = Math.max(0, Math.ceil((expiryMs - nowMs) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}
function isPaidOrder(order: BrowserShopProfileOrder): boolean {
  return !["", "PENDING", "UNPAID", "CREATED"].includes(String(order.status || "").trim().toUpperCase());
}
function isJournalOrder(order: BrowserShopProfileOrder): boolean {
  return order.status === "PENDING" || isPaidOrder(order);
}
function orderStatusLabel(status: string, tr: (key: string) => string): string {
  const normalized = String(status || "").trim().toUpperCase();
  if (["PAID_PENDING_MANUAL", "PENDING_MANUAL"].includes(normalized)) return tr("portal.browser_shop.status_waiting_issuance");
  if (normalized === "PENDING") return tr("portal.browser_shop.status_awaiting_confirmation");
  if (normalized === "PAID_AUTO") return tr("portal.browser_shop.status_confirmed");
  if (["FULFILLED", "APPROVED", "ISSUED"].includes(normalized)) return tr("portal.browser_shop.status_completed");
  if (normalized === "REJECTED") return tr("portal.browser_shop.status_rejected");
  return normalized || tr("portal.browser_shop.status_paid");
}


const SHOP_CHECKOUT_TABBABLE_SELECTOR = [
  "a[href]",
  "area[href]",
  "button:not([disabled])",
  "input:not([disabled]):not([type=\"hidden\"])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "iframe",
  "[contenteditable=\"true\"]",
  "[tabindex]:not([tabindex=\"-1\"])",
].join(",");

type ShopCheckoutInertSnapshot = { hadAttribute: boolean; value: string | null };

function shopCheckoutTabbables(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(SHOP_CHECKOUT_TABBABLE_SELECTOR))
    .filter((element) => {
      if (element.matches(":disabled")) return false;
      if (element.closest('[hidden], [aria-hidden="true"]')) return false;
      const style = window.getComputedStyle(element);
      return style.display !== "none" && style.visibility !== "hidden" && element.getClientRects().length > 0;
    })
    .map((element, index) => ({ element, index }))
    .sort((a, b) => {
      const aTabIndex = a.element.tabIndex;
      const bTabIndex = b.element.tabIndex;
      const aPositive = aTabIndex > 0;
      const bPositive = bTabIndex > 0;
      if (aPositive && bPositive && aTabIndex !== bTabIndex) return aTabIndex - bTabIndex;
      if (aPositive !== bPositive) return aPositive ? -1 : 1;
      return a.index - b.index;
    })
    .map(({ element }) => element);
}

function shopRenderedDialogs(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[role="dialog"]')).filter((dialog) => {
    if (dialog.closest("[hidden]")) return false;
    const style = window.getComputedStyle(dialog);
    return style.display !== "none" && style.visibility !== "hidden" && dialog.getClientRects().length > 0;
  });
}

function shopCheckoutBackgroundTargets(backdrop: HTMLElement): Set<HTMLElement> {
  const targets = new Set<HTMLElement>();
  let current: HTMLElement = backdrop;
  while (current.parentElement && current.parentElement !== document.documentElement) {
    const parent = current.parentElement;
    for (const child of Array.from(parent.children)) {
      // The SDK owns this separate portal; a local Shop modal cannot make it inert.
      if (child instanceof HTMLElement && child !== current && child.id !== OFFICIAL_WALLET_ROOT_ID) targets.add(child);
    }
    if (parent === document.body) break;
    current = parent;
  }
  return targets;
}

export default function BrowserShopPage({ view = "shop" }: { view?: ShopPageView }) {
  const t = useT();
  const { lang } = useContext(LayoutContext);
  const portugueseLocale = useContext(ShopPresentationLocale);
  const localized = (item: BrowserShopCatalogItem, field: "title" | "description", fallback: string): string => {
    // Canonical products use the same locale keys in the catalogue and checkout.
    // Legacy row copy must never override their language or nominal.
    if (itemType(item) === "EFHC_PACKAGE") {
      if (isCustomEfhcPackage(item)) return t(field === "title"
        ? "portal.browser_shop.custom_exchange_title"
        : "portal.browser_shop.custom_exchange_detail");
      const amount = fixedEfhcPackageSlot(item);
      if (amount) return field === "title" ? `${amount} EFHCm` : t("portal.browser_shop.package_default_subtitle");
    }
    if (field === "title") {
      const number = isVipNumberItem(item) ? vipNumberFromItem(item) : "";
      if (number) return `EFHC VIP NFT #${number}`;
      if (isVipAnyItem(item)) return "EFHC VIP NFT";
      if (isVipSelectedPriceItem(item)) return t("portal.browser_shop.vip_selected_price_title");
    }
    // Unrecognised historical products retain the existing compatibility copy.
    if (portugueseLocale || lang === "nl") {
      const regional = item.translations?.[portugueseLocale ?? lang]?.[field];
      if (typeof regional === "string" && regional.trim()) return regional;

    }
    const entry = item.translations?.[lang]?.[field];
    return typeof entry === "string" && entry.trim() ? entry : fallback;
  };
  function renderReferencePrice(item: BrowserShopCatalogItem, method: PayMethod) {
    const reference = referencePriceAmount(item, method);
    if (reference === null) return null;
    return <small className="efhc-shop-reference-price"><s>{reference.amount}</s>
      {reference.discount !== "0" ? <strong className="efhc-shop-discount"> −{reference.discount}%</strong> : null}</small>;
  }
  const router = useRouter();
  const activeTab = view === "shop" ? "shop" : "profile"; // The legacy Orders route is an alias of the unified Profile.
  const auth = useAuthState();
  const snapshot = useSnapshot();
  const accountBalances = useCurrentAccountBalances();
  const {
    session: walletSession,
    restoreSettled,
    modalOpened: walletModalOpened,
    beginShopPaymentConnection: beginPaymentConnection,
    listWallets,
    sendTransaction,
    isUserRejected,
  } = useWalletProvider();
  const { authorizeShopWalletScope, selectRetainedWalletSession,
    requestShopWalletAddition, consumeShopWalletAddition } = useWalletSessionScope();
  const [walletRegistry, setWalletRegistry] = useState<WalletView[]>([]);
  const walletRegistryReady = useRef(false);
  useEffect(() => {
    if (!restoreSettled || walletRegistryReady.current) return;
    let active = true;
    void listWallets("tonconnect").then(wallets => {
      if (!active) return;
      setWalletRegistry(wallets);
      walletRegistryReady.current = wallets.length > 0;
    }).catch(() => undefined);
    return () => { active = false; };
  }, [restoreSettled, listWallets]);
  const [visualProof, setVisualProof] = useState(process.env.NEXT_PUBLIC_EFHC_PAGES_PREVIEW !== "1" && process.env.NEXT_PUBLIC_EFHC_OBSERVABILITY_VISUAL_PROOF === "1");
  const [token, setToken] = useState("");
  const [incomingHandoff, setIncomingHandoff] = useState("");
  const [handoffErrorKey, setHandoffErrorKey] = useState<string | null>(null);
  const pendingHandoff = useRef("");
  // The scoped Shop identity is separate from the external browser's native
  // (possibly guest) account. Retain the previous verified owner across grants.
  const lastScopedShopOwner = useRef("");
  const [selectedSku, setSelectedSku] = useState("");
  const [catalogViewPreference, setCatalogViewPreference] = useState<"grid" | "list" | null>(null);
  const [wideCatalog, setWideCatalog] = useState(false);
  const catalogView = catalogViewPreference ?? (wideCatalog ? "grid" : "list");
  useEffect(() => {
    try {
      const saved = window.localStorage.getItem("efhc.browserShop.catalogView");
      if (saved === "grid" || saved === "list") setCatalogViewPreference(saved);
    } catch { /* A blocked preference store must not affect shopping. */ }
    const media = window.matchMedia("(min-width: 721px)");
    const update = () => setWideCatalog(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const chooseCatalogView = (next: "grid" | "list") => {
    setCatalogViewPreference(next);
    try { window.localStorage.setItem("efhc.browserShop.catalogView", next); }
    catch { /* The in-page choice still works in privacy mode. */ }
  };
  const [globalMethod, setGlobalMethod] = useState<PayMethod>("TON");
  const [currencyChooserOpen, setCurrencyChooserOpen] = useState(false);
  const currencyTriggerRef = useRef<HTMLButtonElement>(null);
  const currencyBackdropRef = useRef<HTMLDivElement>(null);
  const currencyDialogRef = useRef<HTMLElement>(null);
  const [shopContextRestored, setShopContextRestored] = useState(false);
  const [activeIntentId, setActiveIntentId] = useState<DbId | null>(null);
  const [acknowledgedAbort, setAcknowledgedAbort] = useState<{ owner: string; id: DbId } | null>(null);
  const [createdExpiresAt, setCreatedExpiresAt] = useState("");
  const [localError, setLocalError] = useState("");
  const [localNotice, setLocalNotice] = useState("");
  const [walletTxPhase, setWalletTxPhase] = useState<WalletTransactionPhase>("idle");
  const [deniedPaymentCredential, setDeniedPaymentCredential] = useState<string | null>(null);
  const [paymentRecoveryRequired, setPaymentRecoveryRequired] = useState(false);
  const paymentFlight = useRef(false);
  const submissionMounted = useRef(false);
  useEffect(() => {
    submissionMounted.current = true;
    return () => { submissionMounted.current = false; };
  }, []);
  const checkoutFlight = useRef(false);
  const [nowMs, setNowMs] = useState(Date.now());
  const [efhcVipPurchased, setEfhcVipPurchased] = useState(false);
  const [confirmedOrderId, setConfirmedOrderId] = useState("");
  const [checkout, setCheckout] = useState<CheckoutSelection | null>(null);
  const [payerChoice, setPayerChoice] = useState<{ owner: string; address: string } | null>(null);
  const checkoutReviewExpiresAt = useRef(0);
  const recoveredUnsignedReview = useRef(false);
  const deferredWalletAction = useRef<{ desiredAddress: string; selection: CheckoutSelection; token: string; owner: string; tab: ShopPageView; expiresAt: number } | null>(null);
  const [walletRestoreWaiting, setWalletRestoreWaiting] = useState(false);
  const [deliveryChoice, setDeliveryChoice] = useState<{ owner: string; address: string } | null>(null);
  const [walletChooserOpen, setWalletChooserOpen] = useState(false);
  const walletChooserBackdropRef = useRef<HTMLDivElement>(null);
  const walletChooserDialogRef = useRef<HTMLElement>(null);
  const walletChooserCloseButtonRef = useRef<HTMLButtonElement>(null);
  const walletChooserInitiatorRef = useRef<HTMLElement | null>(null);
  const walletChooserWasOpenRef = useRef(false);
  const walletChooserInertSnapshotsRef = useRef(new Map<HTMLElement, ShopCheckoutInertSnapshot>());
  const [pendingWalletConnection, setPendingWalletConnection] = useState(false);
  const pendingWalletScope = useRef<PendingWalletScope | null>(null);
  const [selectedOrder, setSelectedOrder] = useState<BrowserShopProfileOrder | null>(null);
  const orderDetailBackdropRef = useRef<HTMLDivElement>(null);
  const orderDetailDialogRef = useRef<HTMLElement>(null);
  const orderDetailCloseButtonRef = useRef<HTMLButtonElement>(null);
  const orderDetailInitiatorRef = useRef<HTMLElement | null>(null);
  const orderDetailReturnOrderIdRef = useRef("");
  const orderDetailWasOpenRef = useRef(false);
  const orderDetailInertSnapshotsRef = useRef(new Map<HTMLElement, ShopCheckoutInertSnapshot>());
  const [vipSearch, setVipSearch] = useState("");
  const [selectedVipNumber, setSelectedVipNumber] = useState("");
  const [vipFrameHighlight, setVipFrameHighlight] = useState(false);
  const vipFrameTimeout = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (vipFrameTimeout.current !== null) clearTimeout(vipFrameTimeout.current);
  }, []);
  const [customEfhcAmount, setCustomEfhcAmount] = useState("");
  const [reservedVipNumber, setReservedVipNumber] = useState("");
  const [ordersVisibleCount, setOrdersVisibleCount] = useState(ORDERS_PAGE);
  const checkoutBackdropRef = useRef<HTMLDivElement>(null);
  const checkoutDialogRef = useRef<HTMLElement>(null);
  const checkoutCloseButtonRef = useRef<HTMLButtonElement>(null);
  const checkoutInitiatorRef = useRef<HTMLElement | null>(null);
  const checkoutWasOpenRef = useRef(false);
  const checkoutInertSnapshotsRef = useRef(new Map<HTMLElement, ShopCheckoutInertSnapshot>());

  // The TEST gateway requires a verified session even for catalog reads.
  // Do not issue requests during bearer restoration or initial login.
  const authRevision = getAuthSessionRevision();
  const shopReadReady = !incomingHandoff && (Boolean(token) || !isDemoBackendMode() || (auth.authenticated && Boolean(getAuthAuthorizationHeader())));
  const readOnlyShopSession = !visualProof && !token && !incomingHandoff && isDemoGuestSession();
  const paymentCredential = token || String(authRevision);
  const paymentDenied = deniedPaymentCredential === paymentCredential;
  const bootstrapQ = useBrowserShopBootstrap(shopReadReady ? token : "");
  const profileQ = useBrowserShopProfile(shopReadReady ? token : "");
  const accessKey = useBrowserShopAccessKey();
  const createIntent = useBrowserShopCreateIntent(token);
  const purchaseEfhc = useBrowserShopEfhcPurchase(token);
  const statusQ = useBrowserShopIntentStatus(shopReadReady ? token : "", activeIntentId);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const restoreContext = () => {
      const restored = readInitialContext();
      const storedScope = readScopedShopSession();
      if (!lastScopedShopOwner.current && storedScope) lastScopedShopOwner.current = storedScope.global_id;
      if (restored.handoff && pendingHandoff.current !== restored.handoff) {
        pendingHandoff.current = restored.handoff;
        try { window.sessionStorage.removeItem(SCOPE_TOKEN_KEY); } catch { /* tab storage may be unavailable */ }
      }
      if (pendingHandoff.current) {
        setIncomingHandoff(pendingHandoff.current);
        setToken("");
      } else {
        setToken(restored.token);
      }
      setSelectedSku(restored.sku);
      setGlobalMethod(restored.method);
      setShopContextRestored(true);
    };
    restoreContext();
    // A return to the same checkout URL with an issued token fragment does
    // not reload the document. Consume it through the same restoration path.
    window.addEventListener("hashchange", restoreContext);
    const proofWindow = window as Window & { __EFHC_PUBLIC_VISUAL_PROOF__?: boolean };
    const localHost = ["localhost", "127.0.0.1", "::1"].includes(window.location.hostname);
    if (proofWindow.__EFHC_PUBLIC_VISUAL_PROOF__ === true && navigator.webdriver === true && localHost) setVisualProof(true);
    return () => window.removeEventListener("hashchange", restoreContext);
  }, []);

  useEffect(() => {
    if (!incomingHandoff) return;
    const grant = incomingHandoff;
    let current = true;
    setLocalError("");
    setHandoffErrorKey(null);
    void exchangeBrowserShopSession(grant).then(session => {
      if (!current || pendingHandoff.current !== grant) return;
      if (lastScopedShopOwner.current && lastScopedShopOwner.current !== session.global_id) {
        // Never poll, recover or display the previous owner's intent with this
        // credential. Its server-side payment and durable markers stay intact.
        setActiveIntentId(null);
        setCreatedExpiresAt("");
        discardUnsignedShopReview(lastScopedShopOwner.current);
        setCheckout(null);
        setPayerChoice(null);
        setSelectedOrder(null);
        setConfirmedOrderId("");
        setReservedVipNumber("");
        setSelectedVipNumber("");
        setSelectedSku("");
        setCustomEfhcAmount("");
        setEfhcVipPurchased(false);
        setVipSearch("");
        setOrdersVisibleCount(ORDERS_PAGE);
        setPaymentRecoveryRequired(false);
        setDeniedPaymentCredential(null);
        setLocalNotice("");
        setWalletTxPhase("idle");
        deferredWalletAction.current = null;
        setWalletRestoreWaiting(false);
        pendingWalletScope.current = null;
        setPendingWalletConnection(false);
        setDeliveryChoice(null);
        setWalletChooserOpen(false);
      }
      // A refreshed grant for the same verified owner retains active recovery.
      lastScopedShopOwner.current = session.global_id;
      try { window.sessionStorage.setItem(SCOPE_TOKEN_KEY, JSON.stringify(session)); }
      catch { /* retain scoped credential in this page only */ }
      pendingHandoff.current = "";
      setIncomingHandoff("");
      setToken(session.token);
    }).catch(caught => {
      if (!current || pendingHandoff.current !== grant) return;
      pendingHandoff.current = "";
      setIncomingHandoff("");
      setHandoffErrorKey(shopRequestErrorKey(caught));
    });
    return () => { current = false; };
  }, [incomingHandoff]);

  const proofBootstrap = visualProof ? {
    mode: "handoff_bound" as const, tg_linked: true, global_id: "0000001568", wallet_linked: true,
    active_wallet_address: "EQ_VISUAL_PROOF", wallets: [], wallet_sync_required: false,
    bot_open_url: null, telegram_sync_url: null, wallet_sync_url: null,
    storefront_mode: "browser_shop_mvp" as const, access_mode: "telegram_handoff" as const,
    future_game_entry_enabled: false, available_modules: ["catalog", "checkout"],
    flow_truth: null, active_payment: null, intent_history: [],
  } : null;
  const proofCatalog: BrowserShopCatalogItem[] = visualProof ? [
    ...FIXED_EFHC_PACKAGE_AMOUNTS.map((amountText, index) => {
      const amount = Number(amountText);
      return {
        sku: `EFHC_PACKAGE_${amount}`, title: `${amount} EFHCm`, description: t("portal.browser_shop.package_default_subtitle"),
        item_type: "EFHC_PACKAGE", ton_enabled: true, usdt_enabled: true,
        methods: { TON: { price: `${index + 1}.00` }, USDT: { price: (amount * 0.3).toFixed(2) } },
        image_url: null, status: "live", action_mode: "checkout", delivery_mode: "bank_credit",
        quantity_efhc: `${amount}.00000000`, sort_order: amount,
      };
    }),
    {
      sku: CUSTOM_EFHC_PACKAGE_SKU, title: t("portal.browser_shop.custom_exchange_title"), description: t("portal.browser_shop.custom_exchange_detail"),
      item_type: "EFHC_PACKAGE", ton_enabled: true, usdt_enabled: true,
      methods: { TON: { price: "0.01" }, USDT: { price: "0.30" } },
      image_url: null, status: "live", action_mode: "checkout", delivery_mode: "bank_credit",
      quantity_efhc: null, sort_order: 1500,
    },
    {
      sku: "EFHC_VIP_NFT_ANY", title: "EFHC VIP NFT", description: t("portal.browser_shop.nft_waiting_delivery_short"),
      item_type: "NFT_VIP", ton_enabled: true, usdt_enabled: true,
      methods: { TON: { price: "100.00" }, USDT: { price: "150.00" }, EFHC: { price: "500.00000000" } },
      image_url: VIP_0000_IMAGE, status: "live", action_mode: "checkout", delivery_mode: "manual",
      quantity_efhc: null, sort_order: 2000,
    },
    {
      sku: "EFHC_VIP_NFT_SELECTED_PRICE", title: t("portal.browser_shop.vip_selected_price_title"), description: null,
      item_type: "NFT_VIP_SELECTED_PRICE", ton_enabled: true, usdt_enabled: true,
      methods: { TON: { price: "100.00" }, USDT: { price: "150.00" }, EFHC: { price: "750.00000000" } },
      status: "live", quantity_efhc: null, sort_order: 2010,
    },
    ...Array.from({ length: 130 }, (_, index) => {
      const number = String(index + 1).padStart(4, "0");
      return {
        sku: `EFHC_VIP_NFT_NUMBER_${number}`, title: `EFHC VIP NFT #${number}`, description: null,
        item_type: "NFT_VIP_NUMBER", ton_enabled: true, usdt_enabled: true,
        methods: { TON: { price: "100.00" }, USDT: { price: "150.00" }, EFHC: { price: "750.00000000" } },
        status: "live", quantity_efhc: null, sort_order: 2100 + index,
      };
    }),
  ] : [];
  const bootstrap = proofBootstrap || bootstrapQ.data || null;
  const flowTruth = bootstrap?.flow_truth || null;
  const readinessState = String(flowTruth?.readiness_state || "");
  const walletSyncRequired = readinessState === "wallet_sync_required" || Boolean(bootstrap?.wallet_sync_required);
  const resumeIntent = flowTruth?.next_step === "resume_intent";
  const actionDenied = Boolean(flowTruth?.action_denied);
  const canonicalCenter = flowTruth?.canonical_center || "web_profile";
  const rawActiveStatus = statusQ.data || bootstrap?.active_payment || null;
  const activeStatus = acknowledgedAbort && acknowledgedAbort.owner === bootstrap?.global_id &&
    acknowledgedAbort.id === rawActiveStatus?.id &&
    paymentUiState(rawActiveStatus, false) === "checking" ? null : rawActiveStatus;
  const state = paymentUiState(activeStatus, createIntent.isPending);
  const journalOrders = useMemo(
    () => (profileQ.data?.orders || []).filter(isJournalOrder).sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at)),
    [profileQ.data?.orders],
  );
  useEffect(() => {
    if (!selectedOrder) return;
    const current = journalOrders.find(order => order.id === selectedOrder.id);
    if (current && current !== selectedOrder) setSelectedOrder(current);
  }, [journalOrders, selectedOrder]);
  // The catalog supplies product names in the inline Profile order journal and confirmed NFT notice.
  const needsCatalog = activeTab === "shop" || (activeTab === "profile" && journalOrders.length > 0)
    || Boolean(selectedSku && state === "done");
  const catalogQ = useBrowserShopCatalog(needsCatalog && shopReadReady, token);
  const recoveredCatalogCredential = useRef<string | null>(null);
  useEffect(() => {
    // A pre-restoration 401 retained by Smart Refresh must not poison the
    // new authorized visit. Recover once for the verified credential only.
    if (!isDemoBackendMode() || !shopReadReady || !needsCatalog || catalogQ.isFetching ||
        !(catalogQ.error instanceof ApiError) || catalogQ.error.status !== 401 ||
        recoveredCatalogCredential.current === paymentCredential) return;
    recoveredCatalogCredential.current = paymentCredential;
    void catalogQ.refetch({ cancelRefetch: false });
  }, [paymentCredential, shopReadReady, needsCatalog, catalogQ.error, catalogQ.isFetching, catalogQ.refetch]);
  const catalogSource = proofCatalog.length ? proofCatalog : catalogQ.data || [];
  const publishedCatalog = useMemo(() => catalogSource
    .filter(isPublished)
    .filter(isCanonicalFixedEfhcPackage)
    .filter((item) => !LEGACY_VIP_PAYMENT_SKUS.has(String(item.sku || "").trim().toUpperCase())), [catalogSource]);
  function orderProductLabel(rawSku: string): string {
    const sku = String(rawSku || "").trim().toUpperCase();
    const item = publishedCatalog.find((candidate) => candidate.sku.toUpperCase() === sku);
    if (item) return localized(item, "title", item.title);
    const number = sku.match(/^EFHC_VIP_NFT(?:_ANY)?_NUMBER_(\d{4})$/);
    if (number) return `EFHC VIP NFT #${number[1]}`;
    if (/^EFHC_VIP_NFT(?:_ANY)?(?:_SELECTED_PRICE)?$/.test(sku)) return "EFHC VIP NFT";
    const amount = sku.match(/^EFHC_PACKAGE_(\d+)$/);
    if (amount) return `${amount[1]} EFHCm`;
    if (sku === CUSTOM_EFHC_PACKAGE_SKU) return t("portal.browser_shop.custom_exchange_title");
    return "";
  }
  const packageCatalog = useMemo(
    () => publishedCatalog.filter((item) => itemType(item) === "EFHC_PACKAGE").sort((a, b) => Number(a.sort_order || 0) - Number(b.sort_order || 0)),
    [publishedCatalog],
  );
  const vipAnyItem = useMemo(() => publishedCatalog.find(isVipAnyItem) || null, [publishedCatalog]);
  const vipSelectedPriceItem = useMemo(() => publishedCatalog.find(isVipSelectedPriceItem) || null, [publishedCatalog]);
  const vipNumberItems = useMemo(() => {
    const seen = new Set<string>();
    return publishedCatalog.filter(isVipNumberItem).map((item) => ({ item, number: vipNumberFromItem(item) }))
      .filter((entry) => {
        if (!entry.number || seen.has(entry.number)) return false;
        seen.add(entry.number); return true;
      }).sort((a, b) => a.number.localeCompare(b.number));
  }, [publishedCatalog]);
  const visibleVipNumbers = useMemo(() => {
    const query = vipSearch.trim().toLowerCase();
    return vipNumberItems.filter((entry) => !query || entry.number.includes(query) || entry.item.sku.toLowerCase().includes(query)).slice(0, VIP_NUMBER_PAGE);
  }, [vipNumberItems, vipSearch]);

  // Never carry an earlier bootstrap notice over to another checkout.
  const noticeIntent = !activeIntentId || activeStatus?.id === activeIntentId ? activeStatus : null;
  const noticeKey = paymentNotice(noticeIntent, nowMs, walletTxPhase === "signed");
  const expiresAt = activeStatus?.expires_at || createdExpiresAt;
  const paymentWindowClosed = Boolean(expiresAt && Date.parse(expiresAt) <= nowMs);
  const ttl = expiresAt && !paymentWindowClosed ? formatRemaining(expiresAt, nowMs) : "";

  useEffect(() => {
    if (!bootstrap?.active_payment || activeIntentId) return;
    if (acknowledgedAbort && acknowledgedAbort.owner === bootstrap.global_id &&
        acknowledgedAbort.id === bootstrap.active_payment.id) return;
    setActiveIntentId(bootstrap.active_payment.id);
  }, [activeIntentId, bootstrap?.active_payment, bootstrap?.global_id, acknowledgedAbort]);
  useEffect(() => {
    // Next static-route hydration can restore its initial query after the first
    // render. Synchronize technical checkout metadata only after that router
    // state and the explicit Shop context have settled; never re-read a URL
    // method as a currency choice.
    if (!router.isReady || !shopContextRestored) return;
    rememberCheckout(token, selectedSku, globalMethod);
  }, [router.isReady, router.asPath, shopContextRestored, globalMethod, selectedSku, token]);
  useEffect(() => {
    if (!expiresAt || paymentWindowClosed || state === "done" || state === "error") return;
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [expiresAt, state, paymentWindowClosed]);
  useEffect(() => {
    if (state !== "done") return;
    setLocalError(""); setLocalNotice("");
    const orderId = activeStatus?.flow_truth?.order_id;
    if (orderId !== null && orderId !== undefined) {
      setConfirmedOrderId(String(orderId));
      // Confirmed purchases open the Profile with its inline order journal.
      if (router.pathname !== "/shop/profile" && router.pathname !== "/shop/orders") void router.push("/shop/profile");
    }
  }, [activeStatus?.flow_truth?.order_id, router, state]);
  useEffect(() => {
    if (String(activeStatus?.status || "").trim().toUpperCase() !== "EXPIRED") return;
    setSelectedVipNumber("");
    setReservedVipNumber("");
    setCheckout(null);
  }, [activeStatus?.status]);

  // A refetch with data already on screen must not insert a second loading block.
  const initialAccountLoading = Boolean(token) && (
    activeTab === "shop"
      ? !bootstrapQ.data && !profileQ.data && (bootstrapQ.isLoading || profileQ.isLoading)
      : profileQ.isLoading
  );
  const loading = !visualProof && ((needsCatalog && catalogQ.isLoading) || initialAccountLoading ||
    Boolean(incomingHandoff) || (!shopReadReady && ["restoring", "authenticating"].includes(auth.status)));
  const catalogLoadError = !visualProof && shopReadReady && needsCatalog ? catalogQ.error : null;
  const accountLoadError = !visualProof && shopReadReady && token ? bootstrapQ.error || profileQ.error : null;
  const scopedShopOwner = token && !visualProof && bootstrap?.global_id
    && (!profileQ.data?.global_id || profileQ.data.global_id === bootstrap.global_id)
    ? String(bootstrap.global_id) : "";
  const verifiedCheckoutOwner = Boolean(scopedShopOwner && profileQ.data?.global_id === scopedShopOwner &&
    shopReadReady && !accountLoadError && !readOnlyShopSession && !paymentDenied);
  const accountLinked = visualProof || verifiedCheckoutOwner;
  const linkedGlobalId = visualProof ? "0000001568" : verifiedCheckoutOwner ? scopedShopOwner : "";
  const prepayment = useShopPrepayment(SHOP_PREPAYMENT_ENABLED, scopedShopOwner, token, Boolean(checkout), checkout ? prepareSelection(checkout) : null);
  const prepared = Boolean(prepayment.review);
  const reviewPresentForAnotherSelection = prepayment.session?.authoritative === "prepared" && !prepared;
  const authoritativeAmountLabel = prepayment.review ?
    `${methodLabel(prepayment.review.quote.asset)} ${prepayment.review.quote.amount}` : null;
  const prepaymentPending = Boolean(prepayment.session?.operation);
  const prepaymentFinished = ["paid", "canceled", "terminal_unpaid"].includes(prepayment.session?.authoritative || "");
  const prepaymentFenced = Boolean(prepayment.session?.dispatchedFinalAction && !prepaymentFinished);
  const nativeShopOwnerReady = auth.authenticated && !isDemoGuestSession() && Boolean(scopedShopOwner) && String(auth.globalId) === scopedShopOwner && Boolean(getAuthAuthorizationHeader());
  // NFT delivery is the authenticated beneficiary's verified primary address,
  // never the temporarily connected payment wallet.
  const deliveryWallets = (verifiedCheckoutOwner ? profileQ.data?.wallets || [] : [])
    .filter(wallet => wallet.is_active && wallet.proof_verified && Boolean(publicRecipientAddress(wallet.wallet_address)));
  const primaryDeliveryWallets = deliveryWallets.filter(wallet => wallet.is_primary);
  const chosenDeliveryWallet = deliveryChoice && deliveryChoice.owner === scopedShopOwner
    ? deliveryWallets.find(wallet => sameTonAddress(wallet.wallet_address, deliveryChoice.address))
    : primaryDeliveryWallets.length === 1 ? primaryDeliveryWallets[0] : undefined;
  // Revoking an explicitly picked address invalidates this checkout selection;
  // do not silently substitute the new main or the payment wallet.
  const deliveryWalletAddress = chosenDeliveryWallet ? publicRecipientAddress(chosenDeliveryWallet.wallet_address) || "" : "";
  const paymentWalletAddress = walletSession?.adapterId === "tonconnect" ? walletSession.address : "";
  const paymentWalletChain = (walletSession?.raw as { account?: { chain?: unknown } } | null)?.account?.chain;
  // Transport selection is authorized by fresh signed Shop responses, never
  // a native guest, a persisted owner hint or a visual-proof fixture.
  const signedScopeFresh = verifiedCheckoutOwner && !visualProof &&
    bootstrapQ.isFetchedAfterMount && profileQ.isFetchedAfterMount &&
    bootstrapQ.data?.global_id === scopedShopOwner && profileQ.data?.global_id === scopedShopOwner;
  const scopeRefreshRequested = useRef("");
  useEffect(() => {
    if (!shopContextRestored || incomingHandoff || !token || visualProof ||
        scopeRefreshRequested.current === token || bootstrapQ.isFetching || profileQ.isFetching ||
        !bootstrapQ.data || !profileQ.data ||
        (bootstrapQ.isFetchedAfterMount && profileQ.isFetchedAfterMount)) return;
    // A fresh cached page may not normally refetch on mount. For the initial
    // transport owner authorization only, verify both reads once per scope.
    scopeRefreshRequested.current = token;
    void Promise.all([bootstrapQ.refetch({ cancelRefetch: false }), profileQ.refetch({ cancelRefetch: false })]);
  }, [shopContextRestored, incomingHandoff, token, visualProof, bootstrapQ.data,
    profileQ.data, bootstrapQ.isFetching, profileQ.isFetching, bootstrapQ.isFetchedAfterMount,
    profileQ.isFetchedAfterMount, bootstrapQ.refetch, profileQ.refetch]);
  const [signedScopeRevision, setSignedScopeRevision] = useState<{ token: string; revision: string } | null>(null);
  const shopScopeRevision = signedScopeRevision?.token === token ? signedScopeRevision.revision : "";
  const verifiedAddressesKey = JSON.stringify(deliveryWallets.map(wallet => wallet.wallet_address).sort());
  const scopeAuthority = useRef({ token, owner: scopedShopOwner, fresh: signedScopeFresh, verifiedAddressesKey });
  scopeAuthority.current = { token, owner: scopedShopOwner, fresh: signedScopeFresh, verifiedAddressesKey };
  useEffect(() => {
    if (!shopContextRestored || incomingHandoff) return;
    const deniedScope = accountLoadError instanceof ApiError &&
      [401, 403].includes(accountLoadError.status);
    const mismatchedScope = bootstrapQ.isFetchedAfterMount && profileQ.isFetchedAfterMount &&
      bootstrapQ.data && profileQ.data && bootstrapQ.data.global_id !== profileQ.data.global_id;
    if (!token || visualProof || deniedScope || mismatchedScope) {
      void authorizeShopWalletScope(null);
      return;
    }
    if (!signedScopeFresh || bootstrapQ.isFetching || profileQ.isFetching) return;
    const stillCurrent = () => {
      const live = scopeAuthority.current;
      return live.fresh && live.token === token && live.owner === scopedShopOwner &&
        live.verifiedAddressesKey === verifiedAddressesKey;
    };
    let relevant = true;
    // The digest binds the one-shot selection to this exact signed session.
    // Neither the provider nor its durable registry receives the bearer.
    const establish = async () => {
      try {
        const bytes = await window.crypto.subtle.digest("SHA-256", new TextEncoder().encode(token));
        const revision = Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, "0")).join("");
        if (!relevant || !stillCurrent()) return;
        const verifiedAddresses = JSON.parse(verifiedAddressesKey) as string[];
        await authorizeShopWalletScope({ owner: scopedShopOwner, revision, verifiedAddresses, stillCurrent });
        if (relevant && stillCurrent()) setSignedScopeRevision(old =>
          old?.token === token && old.revision === revision ? old : { token, revision });
      } catch {
        if (relevant && stillCurrent()) void authorizeShopWalletScope(null);
      }
    };
    void establish();
    return () => { relevant = false; };
  }, [shopContextRestored, incomingHandoff, token, scopedShopOwner, visualProof,
    accountLoadError, paymentDenied, signedScopeFresh, bootstrapQ.isFetching,
    profileQ.isFetching, bootstrapQ.isFetchedAfterMount, profileQ.isFetchedAfterMount,
    bootstrapQ.data?.global_id, profileQ.data?.global_id, verifiedAddressesKey, authorizeShopWalletScope]);
  const latestRetainedCheckout = useRef({ selection: checkout, owner: scopedShopOwner, token, tab: activeTab,
    blocked: Boolean(!signedScopeFresh || incomingHandoff || paymentRecoveryRequired || paymentFlight.current ||
      pendingWalletConnection || pendingWalletScope.current || prepaymentPending || prepaymentFenced ||
      resumeIntent || actionDenied || state === "checking" || state === "pending" || walletChooserOpen) });
  latestRetainedCheckout.current = { selection: checkout, owner: scopedShopOwner, token, tab: activeTab,
    blocked: Boolean(!signedScopeFresh || incomingHandoff || paymentRecoveryRequired || paymentFlight.current ||
      pendingWalletConnection || pendingWalletScope.current || prepaymentPending || prepaymentFenced ||
      resumeIntent || actionDenied || state === "checking" || state === "pending" || walletChooserOpen) };
  const latestPrepaymentPayer = useRef({ owner: scopedShopOwner, walletAddress: paymentWalletAddress, walletChain: paymentWalletChain, walletRaw: walletSession?.raw, deliveryWalletAddress, token, tab: activeTab as ShopPageView, verifiedCheckoutOwner });
  latestPrepaymentPayer.current = { owner: scopedShopOwner, walletAddress: paymentWalletAddress, walletChain: paymentWalletChain, walletRaw: walletSession?.raw, deliveryWalletAddress, token, tab: activeTab, verifiedCheckoutOwner };
  useEffect(() => {
    if (!SHOP_PREPAYMENT_ENABLED || !scopedShopOwner || !prepayment.session?.refs.intent_id ||
        ["terminal_unpaid", "canceled"].includes(prepayment.session.authoritative)) return;
    const id = prepayment.session.refs.intent_id as DbId; // Lifecycle parser enforces canonical DB ID.
    setActiveIntentId(id);
  }, [scopedShopOwner, prepayment.session?.refs.intent_id, prepayment.session?.authoritative]);
  const paidOrder = SHOP_PREPAYMENT_ENABLED && scopedShopOwner && prepayment.session?.authoritative === "paid"
    ? prepayment.session.refs.order_id : null;
  useEffect(() => {
    if (paidOrder) setConfirmedOrderId(paidOrder);
  }, [paidOrder]);

  // Both settlement signals can describe the same order. A profile read
  // before settlement is insufficient, but the unified Profile can reuse a
  // profile that already shows this owner's paid order.
  const settledOrder = state === "done" ? activeStatus?.flow_truth?.order_id : null;
  // Best effort only on confirmed, scoped results of this checkout; never
  // announce historical orders simply because Profile listed them.
  useEffect(() => {
    if (!verifiedCheckoutOwner || !scopedShopOwner) return;
    if (state === "done" && statusQ.data?.flow_truth?.order_id) {
      publishShopBalanceSignal(scopedShopOwner, statusQ.data.flow_truth.order_id);
    }
    if (paidOrder) publishShopBalanceSignal(scopedShopOwner, paidOrder);
  }, [verifiedCheckoutOwner, scopedShopOwner, state, statusQ.data?.flow_truth?.order_id, paidOrder]);
  const reflected = (id: string) => Boolean(scopedShopOwner && profileQ.data?.global_id === scopedShopOwner &&
    profileQ.data.orders.some(order => order.global_id === scopedShopOwner && String(order.id) === id &&
      ["PAID_AUTO", "PAID_PENDING_MANUAL", "APPROVED", "FULFILLED"].includes(order.status)));
  const latestPurchase = useLatestShopPurchase(token, activeTab === "profile" && Boolean(scopedShopOwner) && profileQ.isError);
  const purchasedOrder = shopOrderIdFromUnknown(latestPurchase);
  const missingOrder = settledOrder && !reflected(String(settledOrder)) ? String(settledOrder)
    : paidOrder && !reflected(paidOrder) ? paidOrder
    : purchasedOrder && !reflected(purchasedOrder) ? purchasedOrder : null;
  const confirmation = missingOrder ? `order:${missingOrder}`
    : state === "done" && !settledOrder ? `intent:${activeStatus?.id}` : null;
  const requestedProfile = useRef<{ token: string; confirmation: string } | null>(null);
  useEffect(() => {
    // Navigation may mount the unified Profile while the confirming read is still in flight.
    // Recheck its result before asking for a missing order, even on failure.
    if (!token || !confirmation || profileQ.isFetching) return;
    if (requestedProfile.current?.token === token && requestedProfile.current.confirmation === confirmation) return;
    requestedProfile.current = { token, confirmation };
    void profileQ.refetch({ cancelRefetch: false });
  }, [token, confirmation, profileQ.isFetching, profileQ.refetch]);

  const walletLinked = visualProof || Boolean(verifiedCheckoutOwner && bootstrap?.wallet_linked && !walletSyncRequired);
  const verifiedProfile = verifiedCheckoutOwner && profileQ.data?.global_id === linkedGlobalId ? profileQ.data : null;
  const mainBalance = visualProof ? "1250.00000000"
    : verifiedProfile?.main_balance ?? (
      auth.authenticated && linkedGlobalId && accountBalances.data?.global_id === linkedGlobalId
        ? accountBalances.data.main_balance
        : snapshot.snap?.profile.global_id === linkedGlobalId ? snapshot.snap?.profile.main_balance || "—" : "—");
  const username = visualProof ? "EFHC Player"
    : (verifiedProfile?.username ?? (snapshot.snap?.profile.global_id === linkedGlobalId ? snapshot.snap?.profile.username : null)) || (linkedGlobalId ? "" : "EFHC");
  useEffect(() => {
    // A committed order can outlive its checkout response (or the document).
    // Remove the fence only for this exact owner's paid SKU + idempotency key.
    if (SHOP_PREPAYMENT_ENABLED || !verifiedCheckoutOwner || !verifiedProfile || profileQ.isFetching) return;
    const attempt = getStoredInternalPurchaseAttempt(scopedShopOwner);
    const orderId = attempt ? findPaidInternalPurchase(verifiedProfile, scopedShopOwner, attempt) : "";
    if (attempt && orderId) {
      clearInternalPurchaseAttempt(scopedShopOwner, attempt.sku, attempt.idempotencyKey);
      setConfirmedOrderId(orderId);
      setEfhcVipPurchased(true);
      setLocalError("");
    }
  }, [verifiedCheckoutOwner, verifiedProfile, scopedShopOwner, profileQ.isFetching]);
  // The authenticated Shop owner receives the purchase. TON Connect is
  // only the payment transport; its current wallet need not belong to that owner.
  const walletTransportReady = restoreSettled && !walletModalOpened;
  const paymentSessionReady = Boolean(walletTransportReady && paymentWalletAddress);

  function sameWalletScope(scope: PendingWalletScope) {
    const latest = latestPrepaymentPayer.current;
    return pendingWalletScope.current === scope && scope.token === latest.token &&
      scope.tab === latest.tab && (!latest.owner || scope.owner === latest.owner);
  }
  function stillWalletScope(scope: PendingWalletScope) {
    const latest = latestPrepaymentPayer.current;
    return sameWalletScope(scope) && latest.verifiedCheckoutOwner && scope.owner === latest.owner;
  }
  function clearWalletScope(scope: PendingWalletScope) {
    if (pendingWalletScope.current !== scope) return false;
    pendingWalletScope.current = null;
    setPendingWalletConnection(false);
    return true;
  }
  useEffect(() => subscribeTonConnectConnectionEnd((end, connectedAddress) => {
    const scope = pendingWalletScope.current;
    if (!scope || !sameWalletScope(scope)) return;
    const latest = latestPrepaymentPayer.current;
    const address = connectedAddress ?? latest.walletAddress;
    // Cancellation can be published while a newly connected SDK account is
    // already present. Let the settled account effect consume that action.
    if (end === "cancelled" && address &&
        (!scope.initialAddress || scope.sawDisconnect || !sameTonAddress(address, scope.initialAddress))) return;
    if (!clearWalletScope(scope)) return;
    if (latest.verifiedCheckoutOwner && latest.owner === scope.owner) {
      setCheckout(scope.selection);
      setWalletTxPhase("idle");
      if (end === "failed") setLocalError(t("wallet.connection_failed"));
    } else {
      // The SDK outcome ends in-memory consent even during transient auth
      // errors. A later verified same-owner visit can restore review only.
      recoveredUnsignedReview.current = false;
    }
  }), [token, scopedShopOwner, activeTab, t]);

  useEffect(() => {
    const scope = pendingWalletScope.current;
    if (!scope) return;
    if (!sameWalletScope(scope)) { clearWalletScope(scope); recoveredUnsignedReview.current = false; return; }
    // A refetch failure is not a new Global ID or a rejected wallet action.
    if (!stillWalletScope(scope)) return;
    if (!paymentWalletAddress) scope.sawDisconnect = true;
    if (walletModalOpened) scope.sawModalOpened = true;
    if (scope.opening || !paymentSessionReady ||
        (scope.initialAddress && !scope.sawDisconnect && !scope.sawModalOpened &&
         sameTonAddress(paymentWalletAddress, scope.initialAddress))) return;
    if (scope.binding) return;
    scope.binding = true;
    void finishShopWalletConnection(scope, paymentWalletAddress);
  }, [pendingWalletConnection, paymentSessionReady, paymentWalletAddress, walletModalOpened, token, scopedShopOwner, activeTab, verifiedCheckoutOwner]);

  async function finishShopWalletConnection(scope: PendingWalletScope, address: string) {
    const sameAccount = () => stillWalletScope(scope) && sameTonAddress(latestPrepaymentPayer.current.walletAddress, address);
    const returnToReview = (key: string) => {
      if (!clearWalletScope(scope) || !stillOwner(scope)) return;
      setCheckout(scope.selection); setPayerChoice(null); setLocalError(t(key));
    };
    if (scope.desiredAddress && !sameTonAddress(scope.desiredAddress, address)) {
      returnToReview("portal.browser_shop.payer_account_mismatch"); return;
    }
    if (!deliveryWallets.some(wallet => sameTonAddress(wallet.wallet_address, address))) {
      try {
        const envelope = proofEnvelope(latestPrepaymentPayer.current.walletRaw, scope.proof);
        if (!envelope) { returnToReview("portal.browser_shop.wallet_binding_unavailable"); return; }
        if (!sameAccount()) return;
        const result = await bindShopPaymentWallet(scope.token, { ...envelope, wallet_app: typeof envelope.wallet_app === "string" ? envelope.wallet_app.slice(0, 32) : null });
        if (!sameTonAddress(result.wallet_address, address)) { returnToReview("wallet.proof_failed"); return; }
        if (!sameAccount()) { returnToReview("wallet.connection_failed"); return; }
        if (!scope.execute) {
          const refreshed = await profileQ.refetch({ cancelRefetch: false });
          if (!sameAccount() || refreshed.error || refreshed.data?.global_id !== scope.owner ||
              !refreshed.data.wallets.some(wallet => wallet.is_active && wallet.proof_verified &&
                sameTonAddress(wallet.wallet_address, address))) {
            returnToReview("portal.browser_shop.wallet_binding_unavailable"); return;
          }
        } else void profileQ.refetch({ cancelRefetch: false });
      } catch { returnToReview("portal.browser_shop.wallet_binding_unavailable"); return; }
    }
    if (!sameAccount() || !clearWalletScope(scope)) return;
    // Explicit Pay resumes exactly once after the official modal settles.
    // Explicit change/choose returns to review without becoming payment consent.
    if (scope.execute && scope.selection && Date.now() < scope.expiresAt && !SHOP_PREPAYMENT_ENABLED) {
      discardUnsignedShopReview(scope.owner);
      void performExternalPayment(scope.selection, address, scope.deliveryWalletAddress);
    } else {
      setPayerChoice({ owner: scope.owner, address });
      setCheckout(scope.selection);
    }
  }

  useEffect(() => {
    const scope = pendingWalletScope.current;
    if (!scope) return;
    const timeout = window.setTimeout(() => {
      if (!clearWalletScope(scope)) return;
      // Expired unsigned consent is not a rejection by the wallet.
      // Return to review, never disconnect or auto-dispatch from a timer.
      if (!stillOwner(scope)) return;
      setCheckout(scope.selection);
      setWalletTxPhase("idle");
    }, Math.max(0, scope.expiresAt - Date.now()));
    return () => window.clearTimeout(timeout);
  }, [pendingWalletConnection, t]);
  function stillOwner(scope: PendingWalletScope) {
    const latest = latestPrepaymentPayer.current;
    return latest.verifiedCheckoutOwner && scope.token === latest.token &&
      scope.owner === latest.owner && scope.tab === latest.tab;
  }

  const terminalNotice = !checkout && state === "error" && noticeKey ? t(noticeKey) : "";
  const explicitRejectionPending = Boolean(verifiedCheckoutOwner && activeStatus &&
    hasExplicitShopRejection(scopedShopOwner, activeStatus.id));
  useEffect(() => {
    if (!explicitRejectionPending || !activeStatus) return;
    if (state === "done" || state === "error" || activeStatus.external_tx_hash) {
      clearExplicitShopRejection(scopedShopOwner, activeStatus.id);
    }
  }, [explicitRejectionPending, activeStatus, state, scopedShopOwner]);
  const pendingTitle = explicitRejectionPending ? "wallet.transaction_rejected" : noticeKey === "portal.browser_shop.intent_not_order"
    ? "history.status_pending"
    : noticeKey ? "common.status" : "portal.browser_shop.awaiting_payment";
  const pendingIntentVisible = Boolean(activeStatus && !["done", "error"].includes(state));
  // Reserved/claimed numbers leave the public catalog; successful payment
  // presentation must use the canonical requested SKU, not inventory visibility.
  const nftPaymentConfirmed = Boolean(
    (isShopNumberSku(selectedSku) || selectedSku === "EFHC_VIP_NFT_ANY" || selectedSku === "EFHC_VIP_NFT") && state === "done",
  ) || efhcVipPurchased;

  function openWebProfile() {
    rememberCheckout(token, selectedSku, globalMethod);
    rememberCurrencyReturn(globalMethod);
    const returnTo = typeof window === "undefined" ? "/shop" : window.location.pathname + window.location.search;
    void router.push(`/web-profile?return_to=${encodeURIComponent(returnTo)}`);
  }
  async function linkWebAccount(selection?: CheckoutSelection) {
    setHandoffErrorKey(null);
    setLocalError(""); setLocalNotice("");
    if (selection) { setSelectedSku(selection.item.sku); setGlobalMethod(selection.method); }
    if (!auth.authenticated || isDemoGuestSession()) { openWebProfile(); return; }
    try {
      const out = await accessKey.mutateAsync();
      const sku = selection?.item.sku || selectedSku;
      const method = selection?.method || globalMethod;
      rememberCurrencyReturn(method);
      window.location.assign(checkoutReturnUrl(appendShopPresentationLocale(out.redirect_url, lang === "pt" ? portugueseLocale ?? "pt-PT" : lang), sku, method));
    } catch { setLocalError(t("portal.browser_shop.open_from_hub_detail")); }
  }
  function openTelegramLink() {
    const url = bootstrap?.telegram_sync_url || bootstrap?.bot_open_url || "";
    if (!url) return; rememberCheckout(token, selectedSku, globalMethod); openExternal(url);
  }
  function syncWallet() {
    const url = bootstrap?.wallet_sync_url || bootstrap?.telegram_sync_url || bootstrap?.bot_open_url || "";
    if (!url) return; rememberCheckout(token, selectedSku, globalMethod); openExternal(url);
  }
  async function copyConfirmedOrderId() {
    if (!confirmedOrderId) return;
    try { await navigator.clipboard.writeText(confirmedOrderId); setLocalNotice(t("portal.browser_shop.order_id_copied")); }
    catch { setLocalError(t("portal.browser_shop.order_id_copy_failed")); }
  }
  function navigateShopPage(page: "shop" | "profile") {
    const path = page === "profile" ? "/shop/profile" : "/shop";
    rememberCheckout(token, selectedSku, globalMethod);
    void router.push(path);
  }
  function chooseGlobalMethod(method: PayMethod) {
    if (currencySelectionLocked) return;
    documentCurrencyChoice = method;
    rememberCurrencyChoice(method);
    setGlobalMethod(method);
    rememberCheckout(token, selectedSku, method);
  }
  function cancelPendingWalletConnection(restoreCheckout: boolean) {
    if (!restoreCheckout) checkoutReviewExpiresAt.current = 0;
    // Cancel only this unsigned queued action. Never disconnect a wallet,
    // create/abort an order, or treat dismissal as a financial outcome.
    const scope = pendingWalletScope.current;
    if (scope && clearWalletScope(scope)) {
      if (!restoreCheckout) discardUnsignedShopReview(scope.owner);
      setCheckout(restoreCheckout ? scope.selection : null);
      setPayerChoice(null);
      setWalletTxPhase("idle");
      return;
    }
    if (!restoreCheckout) {
      discardUnsignedShopReview(scopedShopOwner);
      setCheckout(null); setWalletChooserOpen(false); setDeliveryChoice(null);
      setPayerChoice(null);
    }
  }
  function openCheckout(selection: CheckoutSelection) {
    if (busy || pendingWalletConnection || purchaseBlocked || !isCanonicalCheckout(selection) || !methodAllowed(selection.item, selection.method)) return;
    // The numbered VIP picker is page-local until the existing payment/handoff action.
    if (selection.vipMode !== "selected") setSelectedSku(selection.item.sku);
    discardUnsignedShopReview(scopedShopOwner);
    checkoutReviewExpiresAt.current = Date.now() + UNSIGNED_REVIEW_TTL_MS;
    setDeliveryChoice(null); setWalletChooserOpen(false);
    setGlobalMethod(selection.method); setCheckout(selection); setLocalError(""); setLocalNotice("");
  }
  function openOrderDetail(order: BrowserShopProfileOrder, initiator: HTMLElement | null) {
    orderDetailInitiatorRef.current = initiator;
    orderDetailReturnOrderIdRef.current = String(order.id);
    setSelectedOrder(order);
  }
  function closeOrderDetail() {
    setSelectedOrder(null);
  }
  function openCustomExchange(item: BrowserShopCatalogItem) {
    setCustomEfhcAmount("");
    openCheckout({ item, method: globalMethod });
  }
  function updateCustomExchangeAmount(value: string) {
    const normalized = /^\d*$/.test(value) ? value.replace(/^0+(?=\d)/, "") : customEfhcAmount;
    setCustomEfhcAmount(normalized);
    const amountD8 = customEfhcAmountD8(normalized);
    setCheckout((current) => current && isCustomEfhcPackage(current.item)
      ? { ...current, customEfhcAmountD8: amountD8 || undefined }
      : current);
  }
  function openVipNumberCheckout(selected: { item: BrowserShopCatalogItem; number: string } | undefined) {
    if (!canChooseVipNumber || !selected || !methodAllowed(selected.item, globalMethod)) return;
    setSelectedVipNumber(selected.number);
    openCheckout({ item: selected.item, method: globalMethod, vipMode: "selected", vipNumber: selected.number });
  }
  function activateSelectedVipCard() {
    if (canBuySelectedVip) {
      openVipNumberCheckout(selectedVipEntry);
      return;
    }
    if (!canPromptVipSelection) return;
    if (vipFrameTimeout.current !== null) clearTimeout(vipFrameTimeout.current);
    setVipFrameHighlight(true);
    vipFrameTimeout.current = setTimeout(() => {
      vipFrameTimeout.current = null;
      setVipFrameHighlight(false);
    }, 280);
  }
  function closeWalletChooser() {
    setWalletChooserOpen(false);
  }
  function openDeliveryWalletChooser() {
    if (!checkout || itemType(checkout.item) === "EFHC_PACKAGE" || !verifiedCheckoutOwner ||
        paymentFlight.current || pendingWalletScope.current || !deliveryWallets.length) return;
    setWalletChooserOpen(true);
  }
  function chooseDeliveryWallet(address: string) {
    if (!checkout || itemType(checkout.item) === "EFHC_PACKAGE" || !verifiedCheckoutOwner) return;
    const wallet = deliveryWallets.find(candidate => sameTonAddress(candidate.wallet_address, address));
    const verifiedAddress = wallet ? publicRecipientAddress(wallet.wallet_address) : null;
    if (!verifiedAddress) return;
    setDeliveryChoice({ owner: scopedShopOwner, address: verifiedAddress });
    setWalletChooserOpen(false);
    setLocalError("");
  }

  async function openWalletChooser(selection: CheckoutSelection | null) {
    if (!verifiedCheckoutOwner || !token || !selection || checkoutFlight.current ||
        !walletTransportReady || paymentFlight.current || pendingWalletScope.current) return;
    const stillCurrent = () => {
      const live = latestRetainedCheckout.current;
      return !live.blocked && live.owner === scopedShopOwner && live.token === token &&
        live.tab === activeTab && live.selection === selection &&
        Date.now() < checkoutReviewExpiresAt.current;
    };
    if (!stillCurrent()) return;
    checkoutFlight.current = true;
    setPayerChoice(null);
    try {
      if (paymentWalletAddress) {
        // Add a new official connector in an isolated empty slot. Preserve
        // every existing connection. The next document is unsigned review.
        await switchRetainedCheckoutPayer(selection, "");
        return;
      }
      // A freshly prepared empty slot may run the official connection exactly
      // once. In the ordinary disconnected lane the existing proof path
      // remains available, with no payment consent implied by Add.
      consumeShopWalletAddition({ owner: scopedShopOwner, stillCurrent });
      if (stillCurrent()) await openPaymentConnection(selection, false, "", shopScopeRevision);
    } finally {
      checkoutFlight.current = false;
    }
  }

  function chooseStoredPaymentWallet(address: string, checkoutSelection?: CheckoutSelection) {
    if (checkoutFlight.current || paymentFlight.current || !verifiedCheckoutOwner ||
        !deliveryWallets.some(wallet => sameTonAddress(wallet.wallet_address, address))) return;
    setPayerChoice({ owner: scopedShopOwner, address });
    if (checkoutSelection) {
      // Selection is an unsigned checkpoint; only payCheckout may dispatch.
      if (!busy && !purchaseBlocked && !paymentFlight.current && !pendingWalletConnection && !paymentRecoveryRequired) {
        rememberUnsignedShopReview(scopedShopOwner, checkoutSelection, deliveryWalletAddress, checkoutReviewExpiresAt.current, address);
      }
      void payCheckout(address);
    }
  }

  async function openPaymentConnection(selection: CheckoutSelection | null, execute: boolean, desiredAddress = "", scopeRevision = "") {
    if (!walletTransportReady || !verifiedCheckoutOwner || pendingWalletScope.current || paymentWalletAddress) return;
    const expiresAt = checkoutReviewExpiresAt.current;
    if (!selection || expiresAt <= Date.now()) { setCheckout(selection); return; }
    const scope: PendingWalletScope = {
      token, owner: scopedShopOwner, tab: activeTab,
      selection, execute, deliveryWalletAddress, initialAddress: "",
      sawDisconnect: true, sawModalOpened: false, opening: true, expiresAt,
      desiredAddress, proof: null, binding: false,
    };
    rememberUnsignedShopReview(scope.owner, selection, scope.deliveryWalletAddress, expiresAt, scope.desiredAddress, scopeRevision);
    pendingWalletScope.current = scope;
    setPendingWalletConnection(true);
    setLocalError("");
    setCheckout(null);
    try {
      const saved = deliveryWallets.find(wallet => sameTonAddress(wallet.wallet_address, desiredAddress));
      const target = saved ? matchPrimaryWalletTransport(saved.wallet_app, await listWallets("tonconnect")) : null;
      if (!saved) {
        try { scope.proof = await requestShopWalletProof(scope.token); }
        catch (error) {
          const detail = error instanceof ApiError && error.payload && typeof error.payload === "object" ? (error.payload as Record<string, unknown>).detail : null;
          if (!(error instanceof ApiError && error.status === 409 && detail === "SHOP_WALLET_TELEGRAM_MAPPING_REQUIRED")) throw error;
        }
      }
      if (!stillWalletScope(scope)) return;
      scope.opening = false;
      await beginPaymentConnection(() => stillWalletScope(scope), scope.proof?.ton_proof_payload ?? null, target ?? undefined);
    } catch (caught) {
      if (!clearWalletScope(scope) || !stillOwner(scope)) return;
      setCheckout(selection);
      setWalletTxPhase(isUserRejected(caught) ? "rejected" : "error");
      setLocalError(t(isUserRejected(caught) ? "wallet.connection_rejected" : "wallet.connection_failed"));
    }
  }

  async function performExternalPayment(
    selection: CheckoutSelection,
    payerAddress: string,
    expectedDeliveryWallet: string,
  ) {
    if (paymentFlight.current || paymentRecoveryRequired || !verifiedCheckoutOwner || readOnlyShopSession || paymentDenied || !shopReadReady || catalogLoadError || resumeIntent || actionDenied || state === "checking" || state === "pending" || (activeIntentId && !activeStatus) || !isCanonicalCheckout(selection) || !methodAllowed(selection.item, selection.method)) return;
    const { item, method } = selection;
    const vip = itemType(item) !== "EFHC_PACKAGE";
    const sameDelivery = () => !vip || (Boolean(expectedDeliveryWallet) &&
      sameTonAddress(latestPrepaymentPayer.current.deliveryWalletAddress, expectedDeliveryWallet));
    if (!sameDelivery()) {
      setCheckout(selection);
      setLocalError(`${t("portal.browser_shop.delivery_label")} · ${t("wallet.primary_wallet")}: ${t(latestPrepaymentPayer.current.deliveryWalletAddress ? "portal.browser_shop.wallet_address_select_failed" : "portal.browser_shop.not_connected")}`);
      return;
    }
    const expectedAddress = String(payerAddress || "").trim();
    if (!expectedAddress || !sameTonAddress(paymentWalletAddress, expectedAddress)) {
      setWalletTxPhase("error");
      setLocalError(t("wallet.connection_failed"));
      return;
    }
    paymentFlight.current = true;
    const paymentScope = { owner: scopedShopOwner, token, tab: activeTab };
    const samePaymentScope = () => latestPrepaymentPayer.current.owner === paymentScope.owner &&
      latestPrepaymentPayer.current.token === paymentScope.token && latestPrepaymentPayer.current.tab === paymentScope.tab;
    let issued = false;
    let issueRequested = false;
    let issuedIntentId: DbId | null = null;
    let walletDispatchStarted = false;
    let usdtSenderWallet = "";
    let usdtEndpoint = "";
    const usdtMaster = USDT_JETTON_MASTER_ADDRESS;
    try {
      // Validate the actual official SDK snapshot before reserving an order.
      requireGenesisWalletNetwork(latestPrepaymentPayer.current.walletChain);
      // Resolve the existing common USDT sender wallet before creating a
      // payable order. No reservation is needed for this read-only operation.
      if (method === "USDT") {
        usdtEndpoint = publicRuntimeValue("NEXT_PUBLIC_TON_RPC_ENDPOINT") || GENESIS_JSON_RPC_ENDPOINT;
        requireGenesisJsonRpcEndpoint(usdtEndpoint);
        usdtSenderWallet = await resolveSenderJettonWallet({
          endpoint: usdtEndpoint, ownerAddress: expectedAddress, jettonMasterAddress: usdtMaster,
        });
      }
      if (!samePaymentScope() || !latestPrepaymentPayer.current.verifiedCheckoutOwner ||
          !sameTonAddress(latestPrepaymentPayer.current.walletAddress, expectedAddress) || !sameDelivery()) {
        throw new Error("PAYMENT_WALLET_MISMATCH");
      }
      requireGenesisWalletNetwork(latestPrepaymentPayer.current.walletChain);
      issueRequested = true;
      const issue = SHOP_PREPAYMENT_ENABLED ? await prepayment.run("pay", prepareSelection(selection)) : null;
      if (SHOP_PREPAYMENT_ENABLED && !issue?.payment) {
        if (issue?.intent_id) setActiveIntentId(issue.intent_id);
        if (issue?.state === "issued" || issue?.state === "paid") setCheckout(null);
        if (!issue) setLocalError(t("portal.browser_shop.active_intent_error"));
        return;
      }
      const parsed = issue?.payment ?? await createIntent.mutateAsync({
        token,
        sku: item.sku,
        quantity: 1,
        pay_method: method,
        payer_wallet: expectedAddress,
        delivery_wallet: vip ? expectedDeliveryWallet : null,
        custom_efhc_amount_d8: isCustomEfhcPackage(item) ? selection.customEfhcAmountD8 || null : null,
        client_nonce: globalThis.crypto?.randomUUID?.(),
      });
      if (!samePaymentScope() || String(parsed.global_id) !== scopedShopOwner) {
        // Never poll another owner or sign a response for an obsolete session.
        return;
      }
      issued = true;
      issuedIntentId = parsed.intent_id;
      setActiveIntentId(parsed.intent_id); setCreatedExpiresAt(parsed.expires_at);
      if (selection.vipNumber) setReservedVipNumber(selection.vipNumber);
      setCheckout(null);
      let tx = normalizeTonConnectTx(parsed.tonconnect_tx);
      if (method === "USDT") {
        const plan = buildUsdtTransferPlanFromBrowserShopIntent(parsed, {
          senderOwnerAddress: expectedAddress,
          recipientPolicy: { strategy: "owner_derived_wallet", ownerAddress: parsed.to_wallet },
        });
        // An explicitly different server master must never use a wallet
        // derived for the default master; preserve the exact server snapshot.
        const senderJettonWallet = sameTonAddress(plan.jettonMasterAddress, usdtMaster)
          ? usdtSenderWallet
          : await resolveSenderJettonWallet({ endpoint: usdtEndpoint, ownerAddress: expectedAddress, jettonMasterAddress: plan.jettonMasterAddress });
        tx = buildJettonTransferTonConnectTx(plan, senderJettonWallet);
      }
      if (!tx) throw new Error("WALLET_TX_MISSING");
      const activeWallet = latestPrepaymentPayer.current.walletAddress;
      if (!samePaymentScope() || !latestPrepaymentPayer.current.verifiedCheckoutOwner ||
          !sameTonAddress(activeWallet, expectedAddress) || !sameTonAddress(parsed.payer_wallet, expectedAddress) || !sameDelivery() || (vip && !sameTonAddress(parsed.delivery_wallet, expectedDeliveryWallet)) || String(parsed.global_id) !== scopedShopOwner) {
        throw new Error("PAYMENT_WALLET_MISMATCH");
      }
      requireGenesisWalletNetwork(latestPrepaymentPayer.current.walletChain);
      walletDispatchStarted = true;
      setWalletTxPhase("signing"); const walletResult = await sendTransaction({ ...tx, from: expectedAddress, network: "-239" });
      if (samePaymentScope()) {
        recordTonConnectReceipt(scopedShopOwner, "shop", walletResult);
        setWalletTxPhase("signed");
      }
      // If the wallet returns to Profile rather than the original tab,
      // the same verified owner can still request this exact read/verify
      // pass. UI state updates above retain the original tab guard.
      const sameSubmissionScope = () => submissionMounted.current &&
        latestPrepaymentPayer.current.owner === paymentScope.owner &&
        latestPrepaymentPayer.current.token === paymentScope.token &&
        latestPrepaymentPayer.current.verifiedCheckoutOwner;
      if (sameSubmissionScope()) {
        void notifyBrowserShopSubmitted(paymentScope.token, parsed.intent_id,
          sameSubmissionScope,
          () => { void profileQ.refetch({ cancelRefetch: false }); },
        );
      }
    } catch (caught) {
      const explicitRefusal = caught instanceof WalletUserRejectedError &&
        caught.adapterId === "tonconnect" && caught.explicitRpcRejection;
      if (explicitRefusal && walletDispatchStarted && issuedIntentId) {
        rememberExplicitShopRejection(paymentScope.owner, issuedIntentId);
      }
      if (!samePaymentScope()) return;
      const knownNonDispatch = !walletDispatchStarted ||
        caught instanceof TonConnectNotDispatchedError ||
        (caught instanceof WalletAdapterUnavailableError && caught.adapterId === "tonconnect");
      if (issuedIntentId && (knownNonDispatch || explicitRefusal)) {
        try {
          await abortBrowserShopIntent(token, issuedIntentId,
            explicitRefusal ? "user_rejected" : "client_not_dispatched");
          clearExplicitShopRejection(paymentScope.owner, issuedIntentId);
          if (!samePaymentScope()) return;
          setAcknowledgedAbort({ owner: paymentScope.owner, id: issuedIntentId });
          if (SHOP_PREPAYMENT_ENABLED) await prepayment.run("status").catch(() => null);
          if (!samePaymentScope()) return;
          setActiveIntentId(null);
          setCreatedExpiresAt("");
          setReservedVipNumber("");
          setCheckout(selection);
          setWalletTxPhase("idle");
          setLocalError("");
          await bootstrapQ.refetch({ cancelRefetch: false });
          if (samePaymentScope() && selection.vipNumber) void catalogQ.refetch({ cancelRefetch: false });
          return;
        } catch {
          // Missing server acknowledgement is not proof of cancellation.
          // Preserve the exact existing intent; never dispatch a second send.
        }
      }
      if (!issueRequested) {
        setWalletTxPhase("idle");
        setLocalError(t("wallet.connection_failed"));
      } else if (walletDispatchStarted && isUserRejected(caught)) {
        setWalletTxPhase("rejected");
        setLocalError(t("wallet.transaction_rejected"));
      } else if (walletDispatchStarted) {
        // An SDK exception after dispatch is not proof the wallet rejected
        // signing. Keep the existing intent; never offer another send.
        setWalletTxPhase("error");
        setLocalError(t("portal.browser_shop.active_intent_error"));
      } else if (caught instanceof Error && caught.message === "PAYMENT_WALLET_MISMATCH") {
        setWalletTxPhase("error");
        setLocalError(t("wallet.connection_failed"));
      } else if (issued) {
        // Intent creation succeeded but no wallet command was sent.
        setWalletTxPhase("error");
        setLocalError(t("portal.browser_shop.active_intent_error"));
      } else {
        // API rejection is not a failed wallet transaction.
        setWalletTxPhase("idle");
        setLocalError(t(shopRequestErrorKey(caught)));
        if (caught instanceof ApiError && caught.status === 403) setDeniedPaymentCredential(paymentCredential);
        // Conflict or an uncertain HTTP response can mean an intent exists.
        // Only a fresh read or operator action may resolve that ambiguity.
        if (!(caught instanceof ApiError) || caught.status === 409 || caught.status >= 500 || caught.status === 408) {
          setPaymentRecoveryRequired(true);
        }
      }
    } finally {
      paymentFlight.current = false;
    }
  }

  async function refreshPendingIntent() {
    const id = activeIntentId;
    const owner = scopedShopOwner;
    if (!id || !owner || !token || !verifiedCheckoutOwner ||
        !hasExplicitShopRejection(owner, id)) {
      await statusQ.refetch();
      return;
    }
    if (paymentFlight.current) return;
    paymentFlight.current = true;
    const sameScope = () => latestPrepaymentPayer.current.owner === owner &&
      latestPrepaymentPayer.current.token === token &&
      latestPrepaymentPayer.current.verifiedCheckoutOwner;
    try {
      const fresh = await statusQ.refetch({ cancelRefetch: false });
      if (!sameScope() || fresh.error || fresh.data?.id !== id) return;
      const current = fresh.data;
      if (paymentUiState(current, false) !== "checking" || current.external_tx_hash ||
          Date.parse(current.expires_at) <= Date.now()) {
        clearExplicitShopRejection(owner, id);
        return;
      }
      if (current.status !== "PENDING" || !Number.isFinite(Date.parse(current.expires_at))) return;
      // Retry only cancellation, never the wallet dispatch or payment creation.
      // The signed endpoint independently rejects paid/foreign/inbox-evidenced
      // intents and handles an already committed abort idempotently.
      await abortBrowserShopIntent(token, id, "user_rejected");
      clearExplicitShopRejection(owner, id);
      if (!sameScope()) return;
      setAcknowledgedAbort({ owner, id });
      if (SHOP_PREPAYMENT_ENABLED) await prepayment.run("status").catch(() => null);
      if (!sameScope()) return;
      setActiveIntentId(null);
      setCreatedExpiresAt("");
      setReservedVipNumber("");
      setWalletTxPhase("idle");
      setLocalError("");
      await bootstrapQ.refetch({ cancelRefetch: false });
      if (sameScope()) void catalogQ.refetch({ cancelRefetch: false });
    } catch {
      // Preserve the exact refusal on failed acknowledgement; a later
      // deliberate refresh may retry against a new authoritative status.
    } finally {
      paymentFlight.current = false;
    }
  }

  async function refreshPaymentRecovery() {
    const result = await bootstrapQ.refetch({ cancelRefetch: false });
    if (result.error || result.data?.global_id !== scopedShopOwner || !scopedShopOwner) return;
    if (result.data.active_payment) { setActiveIntentId(result.data.active_payment.id); setCheckout(null); }
    setPaymentRecoveryRequired(false);
    setLocalError(result.data.active_payment ? t("portal.browser_shop.active_intent_error") : "");
  }

  async function executePayment(selection: CheckoutSelection, desiredAddress = "") {
    const { item, method } = selection;
    if (readOnlyShopSession || paymentDenied || paymentRecoveryRequired || paymentFlight.current || catalogLoadError || !shopReadReady || !isCanonicalCheckout(selection) || !methodAllowed(selection.item, selection.method)) return;
    if (token && !verifiedCheckoutOwner) {
      setLocalError(t("error.fallback_auth")); return;
    }
    if (resumeIntent || actionDenied || (activeIntentId && !activeStatus) || state === "checking" || state === "pending") {
      setLocalError(t("portal.browser_shop.active_intent_error")); return;
    }
    setSelectedSku(item.sku); rememberCheckout(token, item.sku, method);
    setLocalError(""); setLocalNotice(""); setWalletTxPhase("idle"); setEfhcVipPurchased(false); setConfirmedOrderId("");
    const vip = itemType(item) !== "EFHC_PACKAGE";
    if (vip && !token) { await linkWebAccount(selection); return; }
    if (vip && verifiedCheckoutOwner && !deliveryWalletAddress) {
      setLocalError(`${t("portal.browser_shop.delivery_label")} · ${t("wallet.primary_wallet")}: ${t("portal.browser_shop.not_connected")}`);
      return;
    }
    // Dormant prepayment wire has no chosen-recipient contract. Do not activate
    // or dispatch it for an explicit non-primary recipient.
    if (SHOP_PREPAYMENT_ENABLED && vip && chosenDeliveryWallet && !chosenDeliveryWallet.is_primary) {
      setLocalError(t("portal.browser_shop.wallet_address_select_failed")); return;
    }
    if (method === "EFHC") {
      if (!vip) { setLocalError(t("portal.browser_shop.efhc_vip_only")); return; }
      if (!verifiedCheckoutOwner || !scopedShopOwner || (SHOP_PREPAYMENT_ENABLED && !nativeShopOwnerReady)) {
        setLocalError(t("portal.browser_shop.efhc_auth_required")); return;
      }
      const owner = scopedShopOwner;
      const stillScoped = () => latestPrepaymentPayer.current.owner === owner &&
        latestPrepaymentPayer.current.token === token && latestPrepaymentPayer.current.verifiedCheckoutOwner;
      const confirm = (orderId: string, attempt?: InternalPurchaseAttempt) => {
        if (!orderId || !stillScoped()) return false;
        if (attempt) clearInternalPurchaseAttempt(owner, attempt.sku, attempt.idempotencyKey);
        publishShopBalanceSignal(owner, orderId);
        setLocalError(""); setLocalNotice("");
        setConfirmedOrderId(orderId); setEfhcVipPurchased(true);
        if (selection.vipNumber && (!attempt || selection.item.sku === attempt.sku)) setReservedVipNumber(selection.vipNumber);
        setCheckout(null);
        // Show the confirmed order in the unified Profile journal.
        void router.push("/shop/profile");
        return true;
      };
      const recover = async (attempt: InternalPurchaseAttempt) => {
        // Read-only reconciliation. Never create a second purchase to recover
        // an ambiguous response or a previously committed legacy response.
        const fresh = await profileQ.refetch({ cancelRefetch: false });
        if (fresh.error || !stillScoped()) return false;
        return confirm(findPaidInternalPurchase(fresh.data, owner, attempt), attempt);
      };
      paymentFlight.current = true;
      let attempt: InternalPurchaseAttempt | undefined;
      try {
        if (!SHOP_PREPAYMENT_ENABLED) {
          const prior = getStoredInternalPurchaseAttempt(owner);
          if (prior) {
            if (await recover(prior)) return;
            if (!stillScoped() || prior.sku !== item.sku) {
              if (stillScoped()) setLocalNotice(t("portal.browser_shop.active_intent_error"));
              return;
            }
          }
          const key = internalPurchaseAttempt(owner, item.sku);
          if (!key) { setLocalError(t("portal.browser_shop.active_intent_error")); return; }
          attempt = { sku: item.sku, idempotencyKey: key };
        }
        if (!SHOP_PREPAYMENT_ENABLED && !attempt) return;
        const result = SHOP_PREPAYMENT_ENABLED
          ? await prepayment.run("pay", prepareSelection(selection))
          : await purchaseEfhc.mutateAsync({ sku: item.sku, quantity: 1, idempotencyKey: attempt?.idempotencyKey ?? "", delivery_wallet: deliveryWalletAddress });
        if (SHOP_PREPAYMENT_ENABLED) {
          if (!result || !("state" in result) || result.state !== "paid" || !confirm(shopOrderIdFromUnknown(result))) {
            if (stillScoped()) setLocalNotice(t("portal.browser_shop.active_intent_error"));
          }
        } else if (attempt) {
          // Typed receipt binds the response to this exact scoped attempt. Old
          // servers may omit order_id; the paid owner profile is authoritative.
          if (result && "ok" in result && result.ok === true && result.sku === attempt.sku && result.idempotency_key === attempt.idempotencyKey &&
              sameTonAddress(result.delivery_wallet, deliveryWalletAddress) &&
              confirm(shopOrderIdFromUnknown(result), attempt)) return;
          if (!await recover(attempt) && stillScoped()) setLocalNotice(t("portal.browser_shop.active_intent_error"));
        }
      } catch (caught) {
        if (attempt && await recover(attempt).catch(() => false)) return;
        if (!stillScoped()) return;
        if (isInsufficientEfhcFunds(caught)) {
          if (attempt && isProvenUnpaidInsufficientEfhc(caught)) {
            clearInternalPurchaseAttempt(owner, attempt.sku, attempt.idempotencyKey);
          }
          setLocalNotice(t("portal.browser_shop.insufficient_funds"));
        }
        else if (attempt) setLocalNotice(t("portal.browser_shop.active_intent_error"));
        else setLocalError(t("portal.browser_shop.efhc_purchase_failed"));
      } finally {
        paymentFlight.current = false;
      }
      return;
    }
    if (!token) { await linkWebAccount(selection); return; }
    if (!walletTransportReady) return;
    if (paymentSessionReady) {
      if (desiredAddress && !sameTonAddress(desiredAddress, paymentWalletAddress)) { setLocalError(t("portal.browser_shop.payer_account_mismatch")); return; }
      discardUnsignedShopReview(scopedShopOwner);
      await performExternalPayment(selection, paymentWalletAddress, deliveryWalletAddress);
      return;
    }
    await openPaymentConnection(selection, true, desiredAddress);
  }
  function deferWalletAction(selection: CheckoutSelection, desiredAddress = "") {
    if (!verifiedCheckoutOwner || !scopedShopOwner || deferredWalletAction.current) return;
    const expiresAt = checkoutReviewExpiresAt.current;
    if (!selection || expiresAt <= Date.now()) return;
    rememberUnsignedShopReview(scopedShopOwner, selection, deliveryWalletAddress, expiresAt, desiredAddress);
    deferredWalletAction.current = { selection, token, owner: scopedShopOwner, tab: activeTab, expiresAt, desiredAddress };
    setWalletRestoreWaiting(true);
  }
  async function switchRetainedCheckoutPayer(selection: CheckoutSelection, desiredAddress: string) {
    const owner = scopedShopOwner;
    const expiresAt = checkoutReviewExpiresAt.current;
    const stillCurrent = () => {
      const live = latestRetainedCheckout.current;
      return !live.blocked && live.owner === owner && live.token === token &&
        live.tab === activeTab && live.selection === selection && checkoutReviewExpiresAt.current === expiresAt && Date.now() < expiresAt &&
        !paymentFlight.current && !pendingWalletScope.current;
    };
    if (!stillCurrent()) return;
    try {
      const [freshBootstrap, freshProfile] = await Promise.all([
        bootstrapQ.refetch({ cancelRefetch: false }), profileQ.refetch({ cancelRefetch: false }),
      ]);
      const selected = !desiredAddress || freshProfile.data?.wallets.some(wallet => wallet.is_active && wallet.proof_verified &&
        sameTonAddress(wallet.wallet_address, desiredAddress));
      if (!stillCurrent()) return;
      if (freshBootstrap.error || freshProfile.error ||
          freshBootstrap.data?.global_id !== owner || freshProfile.data?.global_id !== owner ||
          freshBootstrap.data.active_payment || !selected) {
        setLocalError(t("portal.browser_shop.active_intent_error")); return;
      }
      if (activeIntentId) {
        const freshStatus = await statusQ.refetch({ cancelRefetch: false });
        if (!stillCurrent()) return;
        if (freshStatus.error || freshStatus.data?.id !== activeIntentId ||
            !["EXPIRED", "CANCELED", "FAILED", "CONFIRMED"].includes(String(freshStatus.data.status).toUpperCase())) {
          setLocalError(t("portal.browser_shop.active_intent_error")); return;
        }
      }
      if (!shopScopeRevision || !rememberUnsignedShopReview(owner, selection, deliveryWalletAddress, expiresAt, desiredAddress, shopScopeRevision)) {
        setLocalError(t("portal.browser_shop.active_intent_error")); return;
      }
      if (!desiredAddress) {
        const addition = await requestShopWalletAddition({ owner, stillCurrent });
        if (!stillCurrent()) return;
        if (addition === "reload_required") {
          rememberCheckout(token, selection.item.sku, selection.method);
          window.location.reload();
        } else setLocalError(t("wallet.connection_failed"));
        return;
      }
      const result = await selectRetainedWalletSession({ owner, address: desiredAddress, stillCurrent });
      if (!stillCurrent()) return;
      if (result === "switch_reload_required") {
        rememberCheckout(token, selection.item.sku, selection.method);
        window.location.reload();
        return;
      }
      if (result === "active") {
        // An actual restored address may have arrived while the server reads
        // ran. Present review; no dispatch under stale captured SDK state.
        return;
      }
      // No retained match in a settled disconnected transport: preserve the
      // existing explicit official connection path for this exact saved payer.
      if (!paymentWalletAddress && !latestPrepaymentPayer.current.walletAddress) {
        await openPaymentConnection(selection, true, desiredAddress);
        return;
      }
      setLocalError(t("portal.browser_shop.payer_account_mismatch"));
    } catch {
      if (stillCurrent()) setLocalError(t("portal.browser_shop.active_intent_error"));
    }
  }
  async function confirmCurrentLinkedPayer(selection: CheckoutSelection, address: string) {
    const owner = scopedShopOwner;
    const expiresAt = checkoutReviewExpiresAt.current;
    const stillScopeCurrent = () => {
      const live = scopeAuthority.current;
      return live.fresh && live.owner === owner && live.token === token &&
        live.verifiedAddressesKey === verifiedAddressesKey;
    };
    const stillCurrent = () => {
      const live = latestRetainedCheckout.current;
      return stillScopeCurrent() && !live.blocked && live.selection === selection &&
        live.tab === activeTab && checkoutReviewExpiresAt.current === expiresAt && Date.now() < expiresAt &&
        sameTonAddress(latestPrepaymentPayer.current.walletAddress, address);
    };
    if (!shopScopeRevision || !stillCurrent()) return false;
    try {
      // In an added empty slot, successful proof may have updated the signed
      // profile before the provider effect recorded the new active slot.
      // Finalize that observation before making a financial intent.
      await authorizeShopWalletScope({ owner, revision: shopScopeRevision,
        verifiedAddresses: JSON.parse(verifiedAddressesKey) as string[], stillCurrent: stillScopeCurrent });
      if (!stillCurrent()) return false;
      return await selectRetainedWalletSession({ owner, address, stillCurrent }) === "active" && stillCurrent();
    } catch { return false; }
  }
  async function payCheckout(desiredAddress = payerChoice?.owner === scopedShopOwner ? payerChoice.address : "") {
    if (!checkout || walletChooserOpen || pendingWalletScope.current || pendingWalletConnection || deferredWalletAction.current || checkoutFlight.current || paymentFlight.current || readOnlyShopSession || paymentDenied || paymentRecoveryRequired || catalogLoadError || !shopReadReady || (token && !verifiedCheckoutOwner)) return;
    if (!isCanonicalCheckout(checkout) || !methodAllowed(checkout.item, checkout.method)) return;
    if (checkoutReviewExpiresAt.current <= Date.now()) {
      discardUnsignedShopReview(scopedShopOwner);
      setCheckout(null);
      return;
    }
    checkoutFlight.current = true;
    try {
      if (SHOP_PREPAYMENT_ENABLED) {
        if (!token) { await linkWebAccount(checkout); return; }
        if (!scopedShopOwner || prepaymentPending || prepaymentFenced || reviewPresentForAnotherSelection) return;
        if (!prepared) {
          try {
            const reply = await prepayment.run("prepare", prepareSelection(checkout));
            if (!reply || reply.state !== "prepared") setLocalError(t("portal.browser_shop.active_intent_error"));
          } catch { setLocalError(t("portal.browser_shop.active_intent_error")); }
          return;
        }
      }
      if (checkout.method !== "EFHC" && token && !walletTransportReady) {
        deferWalletAction(checkout, desiredAddress);
        return;
      }
      if (checkout.method !== "EFHC" && desiredAddress &&
          !sameTonAddress(desiredAddress, paymentWalletAddress)) {
        await switchRetainedCheckoutPayer(checkout, desiredAddress);
        return;
      }
      if (checkout.method !== "EFHC" && signedScopeFresh && paymentWalletAddress &&
          deliveryWallets.some(wallet => sameTonAddress(wallet.wallet_address, paymentWalletAddress)) &&
          !await confirmCurrentLinkedPayer(checkout, paymentWalletAddress)) {
        setLocalError(t("wallet.connection_failed")); return;
      }
      await executePayment(checkout, desiredAddress);
    } finally {
      checkoutFlight.current = false;
    }
  }
  // Resume only the explicit, still-current action after the official SDK settles.
  // Closing/changing checkout, changing account/page, or expiry cancels the queued action.
  useEffect(() => {
    const pending = deferredWalletAction.current;
    if (!pending) return;
    const clear = () => {
      if (deferredWalletAction.current !== pending) return false;
      deferredWalletAction.current = null;
      setWalletRestoreWaiting(false);
      return true;
    };
    if (pending.token !== token || pending.owner !== scopedShopOwner || pending.tab !== activeTab
      || (pending.selection && pending.selection !== checkout) || Date.now() >= pending.expiresAt) { clear(); return; }
    if (walletTransportReady && verifiedCheckoutOwner) {
      if (!clear()) return;
      void payCheckout(pending.desiredAddress);
      return;
    }
    const timer = window.setTimeout(clear, pending.expiresAt - Date.now());
    return () => window.clearTimeout(timer);
  }, [walletRestoreWaiting, walletTransportReady, verifiedCheckoutOwner, token, scopedShopOwner, activeTab, checkout]);
  async function cancelPreparedCheckout() {
    // This handler is intentionally separate from close/backdrop/Escape.
    if (!SHOP_PREPAYMENT_ENABLED || !checkout || !prepared || prepaymentPending || prepaymentFenced) return;
    try {
      const reply = await prepayment.run("cancel", prepareSelection(checkout));
      if (reply?.state === "canceled") {
        setCheckout(null);
        setLocalNotice(t("payment.flow.canceled"));
      }
      else setLocalError(t("portal.browser_shop.active_intent_error"));
    } catch { setLocalError(t("portal.browser_shop.active_intent_error")); }
  }

  const busy = createIntent.isPending || purchaseEfhc.isPending || walletTxPhase === "signing" || state === "checking" || state === "pending" || actionDenied || resumeIntent;
  // Eligibility is separate from an in-flight operation: a permission error
  // must never trap the person in the checkout dialog.
  const purchaseBlocked = readOnlyShopSession || paymentDenied || paymentRecoveryRequired || !shopReadReady || Boolean(catalogLoadError) ||
    Boolean(token && !verifiedCheckoutOwner) || Boolean(activeIntentId && !activeStatus);
  const selectedVipEntry = vipNumberItems.find(({ number }) => number === selectedVipNumber);
  const selectedVipAvailable = Boolean(vipSelectedPriceItem && methodAllowed(vipSelectedPriceItem, globalMethod) && vipNumberItems.some(({ item }) => methodAllowed(item, globalMethod)));
  const canChooseVipNumber = selectedVipAvailable && !busy && !purchaseBlocked;
  const canBuySelectedVip = Boolean(canChooseVipNumber && selectedVipEntry && methodAllowed(selectedVipEntry.item, globalMethod));
  const canPromptVipSelection = canChooseVipNumber && !canBuySelectedVip && vipNumberItems.some(({ item }) => methodAllowed(item, globalMethod));
  // A new document can recover only unsigned review, not suspended Pay
  // consent. Re-read the current catalog/owner; the next Pay must be explicit.
  useEffect(() => {
    if (recoveredUnsignedReview.current || activeTab !== "shop" ||
        !verifiedCheckoutOwner || !catalogQ.data || catalogQ.isFetching) return;
    if (checkout || pendingWalletScope.current || deferredWalletAction.current) {
      recoveredUnsignedReview.current = true;
      return;
    }
    const draft = readUnsignedShopReview(scopedShopOwner);
    if (!draft) { recoveredUnsignedReview.current = true; return; }
    if (draft.scopeRevision) {
      if (!shopScopeRevision) return;
      if (draft.scopeRevision !== shopScopeRevision) {
        discardUnsignedShopReview(scopedShopOwner);
        recoveredUnsignedReview.current = true;
        return;
      }
    }
    // A prior unresolved payment blocks all new Pay actions, but it does
    // not invalidate unsigned review. Wait for authoritative terminal state.
    if (busy || purchaseBlocked || actionDenied || resumeIntent ||
        state === "done" ||
        (activeIntentId && !activeStatus)) return;
    recoveredUnsignedReview.current = true;
    const item = publishedCatalog.find(candidate => candidate.sku === draft.sku);
    if (!item) { discardUnsignedShopReview(scopedShopOwner); return; }
    const restored: CheckoutSelection = {item, method:draft.method,
      vipMode:draft.vipMode, vipNumber:draft.vipNumber, customEfhcAmountD8:draft.customAmount};
    if (!isCanonicalCheckout(restored) || !methodAllowed(item, restored.method) ||
        (isCustomEfhcPackage(item) && (!draft.customAmount ||
          customEfhcAmountD8(draft.customAmount.split(".")[0]) !== draft.customAmount))) {
      discardUnsignedShopReview(scopedShopOwner);
      return;
    }
    checkoutReviewExpiresAt.current = draft.expiresAt;
    if (draft.customAmount) setCustomEfhcAmount(draft.customAmount.split(".")[0]);
    if (draft.vipNumber) setSelectedVipNumber(draft.vipNumber);
    if (draft.payerAddress) {
      // Preserve the requested payer identity as unsigned choice only.
      // It grants no connection, binding or permission to send.
      setPayerChoice({owner:scopedShopOwner, address:draft.payerAddress});
    }
    if (itemType(item) !== "EFHC_PACKAGE" && draft.deliveryAddress) {
      // A revoked address stays invalid; don't silently choose another recipient.
      setDeliveryChoice({owner:scopedShopOwner, address:draft.deliveryAddress});
    }
    documentCurrencyChoice = draft.method;
    rememberCurrencyChoice(draft.method);
    setGlobalMethod(draft.method); setSelectedSku(draft.sku); setCheckout(restored);
  }, [activeTab, verifiedCheckoutOwner, scopedShopOwner, catalogQ.data, catalogQ.isFetching,
    publishedCatalog, busy, purchaseBlocked, actionDenied, resumeIntent, state, activeIntentId, activeStatus, checkout, shopScopeRevision]);
  const checkoutOpen = Boolean(checkout);
  const currencySelectionLocked = checkoutOpen || createIntent.isPending || purchaseEfhc.isPending || walletTxPhase === "signing" || state === "checking" || state === "pending" || resumeIntent || Boolean(pendingWalletConnection) || walletRestoreWaiting || prepaymentPending || prepaymentFenced || Boolean(activeIntentId && !activeStatus);

  useEffect(() => {
    if (typeof document === "undefined") return;
    if (checkoutOpen && !checkoutWasOpenRef.current) {
      checkoutInitiatorRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      const initialTarget =
        checkoutDialogRef.current?.querySelector<HTMLElement>("[data-shop-checkout-initial-focus]") ??
        checkoutCloseButtonRef.current;
      initialTarget?.focus({ preventScroll: true });
    }
    if (!checkoutOpen && checkoutWasOpenRef.current) {
      const initiator = checkoutInitiatorRef.current;
      checkoutInitiatorRef.current = null;
      if (initiator?.isConnected) initiator.focus({ preventScroll: true });
    }
    checkoutWasOpenRef.current = checkoutOpen;
  }, [checkoutOpen]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const snapshots = checkoutInertSnapshotsRef.current;
    const restoreElement = (element: HTMLElement, snapshot: ShopCheckoutInertSnapshot) => {
      if (snapshot.hadAttribute) element.setAttribute("inert", snapshot.value ?? "");
      else element.removeAttribute("inert");
    };
    const restoreAll = () => {
      for (const [element, snapshot] of snapshots) restoreElement(element, snapshot);
      snapshots.clear();
    };
    const sync = () => {
      const backdrop = checkoutBackdropRef.current;
      const dialog = checkoutDialogRef.current;
      const topDialog = shopRenderedDialogs().at(-1) ?? null;
      const desired = checkoutOpen && backdrop && dialog && topDialog === dialog
        ? shopCheckoutBackgroundTargets(backdrop)
        : new Set<HTMLElement>();
      for (const [element, snapshot] of snapshots) {
        if (desired.has(element)) continue;
        restoreElement(element, snapshot);
        snapshots.delete(element);
      }
      for (const element of desired) {
        if (!snapshots.has(element)) snapshots.set(element, { hadAttribute: element.hasAttribute("inert"), value: element.getAttribute("inert") });
        element.setAttribute("inert", "");
      }
    };
    if (!checkoutOpen) { restoreAll(); return; }
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(document.body, { childList: true, subtree: true });
    return () => { observer.disconnect(); restoreAll(); };
  }, [checkoutOpen, walletChooserOpen]);

  useEffect(() => {
    if (!checkoutOpen || typeof document === "undefined") return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Tab" && event.key !== "Escape") return;
      const dialog = checkoutDialogRef.current;
      if (!dialog || shopRenderedDialogs().at(-1) !== dialog) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        if (!busy) cancelPendingWalletConnection(false);
        return;
      }
      const tabbables = shopCheckoutTabbables(dialog);
      if (tabbables.length === 0) {
        event.preventDefault();
        dialog.focus({ preventScroll: true });
        return;
      }
      const first = tabbables[0];
      const last = tabbables[tabbables.length - 1];
      const active = document.activeElement;
      if (!(active instanceof HTMLElement) || !dialog.contains(active)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus({ preventScroll: true });
      } else if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus({ preventScroll: true });
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus({ preventScroll: true });
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [busy, checkoutOpen, pendingWalletConnection]);

  const orderDetailOpen = Boolean(selectedOrder);
  useEffect(() => {
    if (currencyChooserOpen && (currencySelectionLocked || orderDetailOpen || walletChooserOpen || walletModalOpened)) {
      setCurrencyChooserOpen(false);
    }
  }, [currencyChooserOpen, currencySelectionLocked, orderDetailOpen, walletChooserOpen, walletModalOpened]);

  // Shop owns the currency chooser; never delegate selection to Android's
  // native select sheet. Restore all inherited inert/focus state on close.
  useEffect(() => {
    if (!currencyChooserOpen || currencySelectionLocked || orderDetailOpen || walletChooserOpen || walletModalOpened) return;
    const backdrop = currencyBackdropRef.current;
    const dialog = currencyDialogRef.current;
    if (!backdrop || !dialog) return;
    const inertSnapshots = new Map<HTMLElement, ShopCheckoutInertSnapshot>();
    const restore = (element: HTMLElement, old: ShopCheckoutInertSnapshot) => {
      if (old.hadAttribute) element.setAttribute("inert", old.value ?? "");
      else element.removeAttribute("inert");
    };
    const sync = () => {
      const desired = shopRenderedDialogs().at(-1) === dialog
        ? shopCheckoutBackgroundTargets(backdrop) : new Set<HTMLElement>();
      for (const [element, old] of inertSnapshots) {
        if (desired.has(element)) continue;
        restore(element, old);
        inertSnapshots.delete(element);
      }
      for (const element of desired) {
        if (!inertSnapshots.has(element)) inertSnapshots.set(element, {
          hadAttribute: element.hasAttribute("inert"), value: element.getAttribute("inert"),
        });
        element.setAttribute("inert", "");
      }
    };
    sync();
    const selected = dialog.querySelector<HTMLElement>('[data-shop-currency-choice][aria-pressed="true"]');
    (selected ?? dialog).focus({ preventScroll: true });
    const observer = new MutationObserver(sync);
    observer.observe(document.body, { childList: true, subtree: true });
    const onKeyDown = (event: KeyboardEvent) => {
      if (shopRenderedDialogs().at(-1) !== dialog) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setCurrencyChooserOpen(false);
        return;
      }
      const options = Array.from(dialog.querySelectorAll<HTMLButtonElement>("[data-shop-currency-choice]"));
      if (["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key) && options.length) {
        event.preventDefault();
        const index = options.findIndex(option => option === document.activeElement);
        const next = event.key === "Home" ? 0 : event.key === "End" ? options.length - 1
          : (index + (event.key === "ArrowDown" ? 1 : options.length - 1) + options.length) % options.length;
        options[next].focus({ preventScroll: true });
        return;
      }
      if (event.key !== "Tab") return;
      const tabbables = shopCheckoutTabbables(dialog);
      const first = tabbables[0];
      const last = tabbables[tabbables.length - 1];
      const active = document.activeElement;
      if (!first || !last) { event.preventDefault(); dialog.focus({ preventScroll: true }); return; }
      if (!(active instanceof HTMLElement) || !dialog.contains(active) || (event.shiftKey && active === first) || (!event.shiftKey && active === last)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus({ preventScroll: true });
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      observer.disconnect();
      document.removeEventListener("keydown", onKeyDown, true);
      for (const [element, old] of inertSnapshots) restore(element, old);
      if (currencyTriggerRef.current?.isConnected && !currencyTriggerRef.current.disabled) {
        currencyTriggerRef.current.focus({ preventScroll: true });
      }
    };
  }, [currencyChooserOpen, currencySelectionLocked, orderDetailOpen, walletChooserOpen, walletModalOpened]);
  useEffect(() => {
    if (walletChooserOpen && (!checkout || itemType(checkout.item) === "EFHC_PACKAGE" || !verifiedCheckoutOwner)) setWalletChooserOpen(false);
  }, [walletChooserOpen, checkout, verifiedCheckoutOwner]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    if (walletChooserOpen && !walletChooserWasOpenRef.current) {
      walletChooserInitiatorRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      const initialTarget =
        walletChooserDialogRef.current?.querySelector<HTMLElement>('[data-linked-wallet-id][data-active="true"]') ??
        walletChooserDialogRef.current?.querySelector<HTMLElement>('[data-linked-wallet-id]') ??
        walletChooserCloseButtonRef.current;
      initialTarget?.focus({ preventScroll: true });
    }
    if (!walletChooserOpen && walletChooserWasOpenRef.current) {
      const initiator = walletChooserInitiatorRef.current;
      walletChooserInitiatorRef.current = null;
      if (initiator?.isConnected) initiator.focus({ preventScroll: true });
    }
    walletChooserWasOpenRef.current = walletChooserOpen;
  }, [walletChooserOpen]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const snapshots = walletChooserInertSnapshotsRef.current;
    const restoreElement = (element: HTMLElement, snapshot: ShopCheckoutInertSnapshot) => {
      if (snapshot.hadAttribute) element.setAttribute("inert", snapshot.value ?? "");
      else element.removeAttribute("inert");
    };
    const restoreAll = () => {
      for (const [element, snapshot] of snapshots) restoreElement(element, snapshot);
      snapshots.clear();
    };
    const sync = () => {
      const backdrop = walletChooserBackdropRef.current;
      const dialog = walletChooserDialogRef.current;
      const topDialog = shopRenderedDialogs().at(-1) ?? null;
      const desired = walletChooserOpen && backdrop && dialog && topDialog === dialog
        ? shopCheckoutBackgroundTargets(backdrop)
        : new Set<HTMLElement>();
      for (const [element, snapshot] of snapshots) {
        if (desired.has(element)) continue;
        restoreElement(element, snapshot);
        snapshots.delete(element);
      }
      for (const element of desired) {
        if (!snapshots.has(element)) snapshots.set(element, { hadAttribute: element.hasAttribute("inert"), value: element.getAttribute("inert") });
        element.setAttribute("inert", "");
      }
    };
    if (!walletChooserOpen) { restoreAll(); return; }
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(document.body, { childList: true, subtree: true });
    return () => { observer.disconnect(); restoreAll(); };
  }, [checkoutOpen, orderDetailOpen, walletChooserOpen]);

  useEffect(() => {
    if (!walletChooserOpen || typeof document === "undefined") return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Tab" && event.key !== "Escape") return;
      const dialog = walletChooserDialogRef.current;
      if (!dialog || shopRenderedDialogs().at(-1) !== dialog) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        closeWalletChooser();
        return;
      }
      const tabbables = shopCheckoutTabbables(dialog);
      if (tabbables.length === 0) {
        event.preventDefault();
        dialog.focus({ preventScroll: true });
        return;
      }
      const first = tabbables[0];
      const last = tabbables[tabbables.length - 1];
      const active = document.activeElement;
      if (!(active instanceof HTMLElement) || !dialog.contains(active)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus({ preventScroll: true });
      } else if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus({ preventScroll: true });
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus({ preventScroll: true });
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [walletChooserOpen]);


  useEffect(() => {
    if (typeof document === "undefined") return;
    if (orderDetailOpen && !orderDetailWasOpenRef.current) {
      if (!orderDetailInitiatorRef.current) {
        orderDetailInitiatorRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      }
      orderDetailCloseButtonRef.current?.focus({ preventScroll: true });
    }
    if (!orderDetailOpen && orderDetailWasOpenRef.current) {
      let target = orderDetailInitiatorRef.current;
      if (!target?.isConnected && orderDetailReturnOrderIdRef.current) {
        target = Array.from(document.querySelectorAll<HTMLElement>("[data-order-detail-id]")).find(
          (element) => element.dataset.orderDetailId === orderDetailReturnOrderIdRef.current,
        ) ?? null;
      }
      orderDetailInitiatorRef.current = null;
      orderDetailReturnOrderIdRef.current = "";
      if (target?.isConnected) target.focus({ preventScroll: true });
    }
    orderDetailWasOpenRef.current = orderDetailOpen;
  }, [orderDetailOpen]);

  useEffect(() => {
    if (typeof document === "undefined") return;
    const snapshots = orderDetailInertSnapshotsRef.current;
    const restoreElement = (element: HTMLElement, snapshot: ShopCheckoutInertSnapshot) => {
      if (snapshot.hadAttribute) element.setAttribute("inert", snapshot.value ?? "");
      else element.removeAttribute("inert");
    };
    const restoreAll = () => {
      for (const [element, snapshot] of snapshots) restoreElement(element, snapshot);
      snapshots.clear();
    };
    const sync = () => {
      const backdrop = orderDetailBackdropRef.current;
      const dialog = orderDetailDialogRef.current;
      const topDialog = shopRenderedDialogs().at(-1) ?? null;
      const desired = orderDetailOpen && backdrop && dialog && topDialog === dialog
        ? shopCheckoutBackgroundTargets(backdrop)
        : new Set<HTMLElement>();
      for (const [element, snapshot] of snapshots) {
        if (desired.has(element)) continue;
        restoreElement(element, snapshot);
        snapshots.delete(element);
      }
      for (const element of desired) {
        if (!snapshots.has(element)) snapshots.set(element, { hadAttribute: element.hasAttribute("inert"), value: element.getAttribute("inert") });
        element.setAttribute("inert", "");
      }
    };
    if (!orderDetailOpen) { restoreAll(); return; }
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(document.body, { childList: true, subtree: true });
    return () => { observer.disconnect(); restoreAll(); };
  }, [orderDetailOpen]);

  useEffect(() => {
    if (!orderDetailOpen || typeof document === "undefined") return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Tab" && event.key !== "Escape") return;
      const dialog = orderDetailDialogRef.current;
      if (!dialog || shopRenderedDialogs().at(-1) !== dialog) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        closeOrderDetail();
        return;
      }
      const tabbables = shopCheckoutTabbables(dialog);
      if (tabbables.length === 0) {
        event.preventDefault();
        dialog.focus({ preventScroll: true });
        return;
      }
      const first = tabbables[0];
      const last = tabbables[tabbables.length - 1];
      const active = document.activeElement;
      if (!(active instanceof HTMLElement) || !dialog.contains(active)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus({ preventScroll: true });
      } else if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus({ preventScroll: true });
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus({ preventScroll: true });
      }
    };
    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [orderDetailOpen]);




  return (
    <main
      className="efhc-browser-shop-landing" data-public-surface="browser-shop"
      data-browser-shop-composition="compact-catalog-sections-v218" data-browser-shop-product-surface="separate-standard-shop-v248"
      data-browser-shop-checkout="global-currency-modal"
      data-browser-shop-linking="telegram-web-return" data-browser-shop-polling="react-query-5000ms"
      data-browser-shop-ttl={ttl || "none"} data-wallet-transaction={walletTxPhase} data-tonconnect-transaction={walletTxPhase}
      data-browser-shop-no-bottom-menu="true" data-browser-shop-readiness={readinessState || "unknown"}
      data-browser-shop-resume-intent={resumeIntent ? "true" : "false"} data-browser-shop-canonical-center={canonicalCenter}
      data-browser-shop-public-route={view === "orders" ? "/shop/orders" : activeTab === "profile" ? "/shop/profile" : "/shop"} data-browser-shop-renderer="canonical-production-external"
      data-browser-shop-vps-surface="separate-document-same-host" data-browser-shop-fixed-packages="10-50-100-150-200-250-300-350-500-750-1000-1500-2000-2500-3000" data-browser-shop-package-model="15-fixed-plus-exchange-plus-vip-17-total"
      data-browser-shop-vip-number-model="four-digit-sku-0001-9999-0000-display-only"
      data-browser-shop-vip-price-model="six-admin-prices-two-sku-tiers"
      data-browser-shop-vip-wallet-gate="payment-session-only"
      data-browser-shop-wallet-choice="official-tonconnect-payment-payer"
      data-browser-shop-vip-reservation="atomic-backend-lock-active"
      data-browser-shop-vip-visible-limit="100-no-expansion" data-browser-shop-external-payment="payment-intent-chain-reconciliation-active"
    >
      <div className="efhc-browser-shop-landing_container">
        {catalogLoadError ? <section className="efhc-shop-landing_notice is-error" role="status"><div><strong>{t("common.load_error")}</strong><p>{t(shopRequestErrorKey(catalogLoadError))}</p></div><Button onClick={() => void catalogQ.refetch({ cancelRefetch: false })} disabled={catalogQ.isFetching}>{t("common.refresh")}</Button></section> : null}
        {accountLoadError ? <section className="efhc-shop-landing_notice is-error" role="status"><div><strong>{t("portal.browser_shop.profile_label")}</strong><p>{t(shopRequestErrorKey(accountLoadError))}</p></div>{accountLoadError instanceof ApiError && accountLoadError.status === 401 && auth.authenticated && !isDemoGuestSession() ? <Button onClick={() => void linkWebAccount()} disabled={accessKey.isPending}>{t("portal.browser_shop.connect_web_profile")}</Button> : <Button onClick={() => void Promise.all([bootstrapQ.refetch(), profileQ.refetch()])} disabled={bootstrapQ.isFetching || profileQ.isFetching}>{t("common.refresh")}</Button>}</section> : null}
        {(readOnlyShopSession || paymentDenied) && !handoffErrorKey ? <section className="efhc-shop-landing_notice" role="status"><strong>{t("error.fallback_permission")}</strong></section> : null}
        <section className="efhc-shop-catalog-toolbar" data-shop-nav-layout="compact-row" aria-label={t("portal.browser_shop.shop_navigation")}>
          <div className="efhc-shop-catalog-tabs" role="tablist">
            <button type="button" role="tab" aria-selected={activeTab === "shop"} onClick={() => navigateShopPage("shop")}>{t("portal.browser_shop.nav_shop")}</button>
            <button type="button" role="tab" aria-selected={activeTab === "profile"} onClick={() => navigateShopPage("profile")}>{t("portal.browser_shop.nav_profile")}</button>
          </div>
          <button
            ref={currencyTriggerRef}
            type="button"
            className="efhc-shop-currency-select"
            data-shop-currency-trigger="true"
            aria-haspopup="dialog"
            aria-expanded={currencyChooserOpen}
            aria-controls={currencyChooserOpen ? "shopCurrencyDialog" : undefined}
            aria-label={t("portal.browser_shop.currency_label")}
            aria-description={methodLabel(globalMethod)}
            value={globalMethod}
            disabled={currencySelectionLocked}
            onClick={() => setCurrencyChooserOpen(open => !open)}
          >
            <span>{methodLabel(globalMethod)}</span>
            <span aria-hidden="true">▾</span>
          </button>
        </section>

        {loading ? <LoadingIndicator /> : null}
        {activeTab === "shop" ? <section className="efhc-shop-landing_account" data-account-linked={accountLinked ? "true" : "false"} data-browser-shop-profile={accountLinked ? "connected" : "guest"} data-profile-global-id={linkedGlobalId || "none"} data-wallet-linked={walletLinked ? "true" : "false"}>
          <div className="efhc-shop-landing_account-copy"><span>{accountLinked ? t("portal.browser_shop.linked") : t("portal.browser_shop.guest")}</span><strong>{username}{linkedGlobalId ? `${username ? " · " : ""}Global ID ${linkedGlobalId}` : ""}</strong><small>EFHCm {mainBalance}</small>
          {deliveryWallets.length ? <div data-shop-account-linked-wallets="true" style={{display:"grid",gap:".25rem",minWidth:0}}>
            <small>{t("wallet.linked_wallets")}</small>
            {deliveryWallets.map((wallet, index) => <WalletAddressVerification key={String(wallet.id)} address={wallet.wallet_address} walletApp={wallet.wallet_app} walletRegistry={walletRegistry} label={wallet.is_primary ? t("portal.browser_shop.primary_wallet") : `${t("portal.browser_shop.additional_wallet")} ${index + 1}`} selection={{onSelect: () => chooseStoredPaymentWallet(wallet.wallet_address), pressed: payerChoice?.owner === scopedShopOwner && sameTonAddress(payerChoice.address, wallet.wallet_address)}} />)}
          </div> : null}</div>
          <div className="efhc-shop-landing_account-actions">
            {!accountLinked ? <Button onClick={openWebProfile}>{t("portal.browser_shop.login_or_create_profile")}</Button> : null}
            {accountLinked && !token ? <Button onClick={() => void linkWebAccount()} disabled={accessKey.isPending}>{t("portal.browser_shop.connect_web_profile")}</Button> : null}

          </div>
        </section> : null}

        <div className="efhc-shop-landing_status-stack" aria-live="polite">
          {pendingWalletConnection && !checkout && !walletModalOpened ? <section className="efhc-shop-landing_notice" role="status"><strong>{t("wallet.connection_waiting")}</strong><Button variant="secondary" onClick={() => cancelPendingWalletConnection(true)}>{t("common.cancel")}</Button></section> : null}
          {paymentRecoveryRequired && !checkout ? <section className="efhc-shop-landing_notice" role="status"><strong>{t("portal.browser_shop.active_intent_error")}</strong><Button onClick={() => void refreshPaymentRecovery()} disabled={bootstrapQ.isFetching}>{t("common.refresh")}</Button></section> : null}
          {pendingIntentVisible ? <section className="efhc-shop-landing_notice" data-shop-rejected-intent={explicitRejectionPending || undefined}><div><strong>{t(pendingTitle)}</strong><p>{explicitRejectionPending ? t("portal.browser_shop.active_intent_error") : noticeKey ? t(noticeKey) : <>{ttl ? `${ttl}. ` : ""}{t("portal.browser_shop.intent_not_order")}</>}</p></div>{activeIntentId ? <Button variant="secondary" onClick={() => void refreshPendingIntent()} disabled={statusQ.isFetching}>{t("common.refresh")}</Button> : null}</section> : null}
          {nftPaymentConfirmed ? <section className="efhc-shop-landing_notice is-success"><div><strong>{t("portal.browser_shop.nft_waiting_delivery_short")}</strong><p>{reservedVipNumber ? `VIP NFT #${reservedVipNumber}. ` : ""}{t("portal.browser_shop.nft_waiting_delivery")}</p></div></section> : null}
          {confirmedOrderId ? <section className="efhc-shop-landing_notice is-success" data-browser-shop-confirmed-order-id={confirmedOrderId}><div><strong>{t("portal.browser_shop.order_id_title")}</strong><p>#{confirmedOrderId}</p></div><Button variant="secondary" onClick={() => void copyConfirmedOrderId()}>{t("portal.browser_shop.copy_order_id")}</Button></section> : null}
          {walletTxPhase === "signing" ? <section className="efhc-shop-landing_notice"><div><strong>{t("wallet.transaction_signing")}</strong><p>{t("wallet.transaction_signing_detail")}</p></div></section> : null}
          {!checkout && handoffErrorKey && !localError ? <section className="efhc-shop-landing_notice is-error"><div><strong>{t("common.error")}</strong><p>{t(handoffErrorKey)}</p></div></section> : null}
          {!checkout && localError ? <section className="efhc-shop-landing_notice is-error"><div><strong>{t("common.error")}</strong><p>{localError}</p></div></section> : null}
          {localNotice || terminalNotice ? <section className="efhc-shop-landing_notice is-success"><strong>{localNotice || terminalNotice}</strong></section> : null}
        </div>

        {activeTab === "shop" ? <div className="efhc-shop-catalog-stack">
          <section id="packages" className="efhc-shop-catalog-section" aria-labelledby="packagesTitle">
            <div className="efhc-shop-catalog-heading"><figure className="efhc-shop-catalog-visual is-coin"><img src={"/assets/efhc/efhc_coin_256.png"} alt="EFHC" /><figcaption>EFHC</figcaption></figure><header className="efhc-shop-catalog-heading-copy"><span>EFHC</span><h1 id="packagesTitle">{t("portal.browser_shop.coins_title")}</h1><p>{t("portal.browser_shop.coins_detail")}</p><div className="efhc-shop-catalog-view-toggle" role="group" aria-label={t("shop_ui.catalog_layout")}><button type="button" aria-pressed={catalogView === "grid"} aria-label={t("shop_ui.layout_grid")} title={t("shop_ui.layout_grid")} onClick={() => chooseCatalogView("grid")}><svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="1.7">{[3,13].flatMap(x => [3,13].map(y => <rect key={`${x}-${y}`} x={x} y={y} width="8" height="8" rx="1.5" />))}</svg></button><button type="button" aria-pressed={catalogView === "list"} aria-label={t("shop_ui.layout_list")} title={t("shop_ui.layout_list")} onClick={() => chooseCatalogView("list")}><svg viewBox="0 0 24 24" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">{[5,12,19].map(y => <g key={y}><circle cx="4" cy={y} r="1.2" /><path d={`M8 ${y}H21`} /></g>)}</svg></button></div></header></div>
            <div className="efhc-shop-catalog-copy">
              <div className="efhc-shop-text-products" data-shop-catalog-view={catalogView} data-browser-shop-product-count={FIXED_EFHC_PACKAGE_AMOUNTS.length + 1} data-browser-shop-total-products="17" data-browser-shop-desktop-layout="8-left-8-right">
                {FIXED_EFHC_PACKAGE_AMOUNTS.map((amount) => {
                  const item = packageCatalog.find((candidate) => fixedEfhcPackageSlot(candidate) === amount) || null;
                  const available = Boolean(item && methodAllowed(item, globalMethod));
                  const enabled = available && !busy && !purchaseBlocked;
                  const displayTitle = `${amount} EFHCm`;
                  return <button key={amount} type="button" className="efhc-shop-text-product" data-checkout-sku={item?.sku || `EFHC_PACKAGE_${amount}`} data-browser-shop-pay-method={globalMethod} data-browser-shop-package-slot={amount} disabled={!enabled} onClick={() => { if (item) openCheckout({ item, method: globalMethod }); }}><span className="efhc-shop-product-main"><img className="efhc-shop-package-thumb" src="/assets/efhc/efhc_coin_256.png" alt="" /><span className="efhc-shop-product-copy"><strong>{displayTitle}</strong><small>{item ? localized(item, "description", t("portal.browser_shop.package_default_subtitle")) : t("portal.browser_shop.package_default_subtitle")}</small></span></span><span className="efhc-shop-product-price"><b data-shop-price-currency="true">{item && available ? `${priceAmountOnly(item, globalMethod)} ${methodLabel(globalMethod)}` : t("portal.browser_shop.unavailable")}</b>{item && available ? renderReferencePrice(item, globalMethod) : null}{enabled ? <span className="efhc-shop-product-buy-action">{t("shop_ui.buy")}</span> : null}</span></button>;
                })}
                {(() => {
                  const item = packageCatalog.find(isCustomEfhcPackage) || null;
                  const available = Boolean(item && methodAllowed(item, globalMethod));
                  const enabled = available && !busy && !purchaseBlocked;
                  return <button type="button" className="efhc-shop-text-product" data-checkout-sku={CUSTOM_EFHC_PACKAGE_SKU} data-browser-shop-package-slot="exchange" disabled={!enabled} onClick={() => { if (item) openCustomExchange(item); }}><span className="efhc-shop-product-main"><img className="efhc-shop-package-thumb" src="/assets/efhc/efhc_coin_256.png" alt="" /><span className="efhc-shop-product-copy"><strong>{t("portal.browser_shop.custom_exchange_title")}</strong><small>{t("portal.browser_shop.custom_exchange_detail")}</small></span></span><span className="efhc-shop-product-price"><small>{item && available ? customRateLabel(item, globalMethod) : methodLabel(globalMethod)}</small><b>{available ? "1+ EFHCm" : t("portal.browser_shop.unavailable")}</b>{enabled ? <span className="efhc-shop-product-buy-action">{t("shop_ui.buy")}</span> : null}</span></button>;
                })()}
              </div>
            </div>
          </section>

          <section id="vip" className="efhc-shop-catalog-section is-vip" aria-labelledby="vipTitle">
            <div className="efhc-shop-catalog-heading"><figure className="efhc-shop-catalog-visual is-nft" data-vip-display-number="0000-unavailable"><img src={VIP_0000_IMAGE} alt="EFHC VIP NFT 0000" referrerPolicy="no-referrer" onError={(event) => { const image = event.currentTarget; if (image.dataset.fallback === "true") return; image.dataset.fallback = "true"; image.src = "/assets/efhc/efhc_coin_256.png"; }} /><figcaption>EFHC VIP NFT · 0000</figcaption></figure><header className="efhc-shop-catalog-heading-copy"><span>VIP NFT</span><h2 id="vipTitle">EFHC VIP NFT</h2></header></div>
            <div className="efhc-shop-catalog-copy">
              <div className="efhc-shop-vip-modes">
                <button type="button" className="efhc-shop-text-product" data-shop-vip-buy="any" disabled={!vipAnyItem || !methodAllowed(vipAnyItem, globalMethod) || busy || purchaseBlocked} onClick={() => { if (vipAnyItem) openCheckout({ item: vipAnyItem, method: globalMethod, vipMode: "any" }); }}><span className="efhc-shop-product-copy"><strong>{t("portal.browser_shop.vip_any_title")}</strong><small>{t("portal.browser_shop.vip_any_detail")}</small></span><span className="efhc-shop-product-price"><b data-shop-price-currency="true">{vipAnyItem && methodAllowed(vipAnyItem, globalMethod) ? `${priceAmountOnly(vipAnyItem, globalMethod)} ${methodLabel(globalMethod)}` : t("portal.browser_shop.unavailable")}</b>{vipAnyItem && methodAllowed(vipAnyItem, globalMethod) && !busy && !purchaseBlocked ? <span className="efhc-shop-product-buy-action">{t("shop_ui.buy")}</span> : null}</span></button>
                <button type="button" className="efhc-shop-text-product" data-shop-vip-buy="selected" data-shop-vip-empty={!canBuySelectedVip} data-shop-vip-frame={vipFrameHighlight && canPromptVipSelection} disabled={purchaseBlocked || (!canBuySelectedVip && !canPromptVipSelection)} onClick={activateSelectedVipCard}><span className="efhc-shop-product-copy"><strong>{t("portal.browser_shop.vip_select_title")}</strong><small>{t("portal.browser_shop.vip_select_detail")}</small></span><span className="efhc-shop-product-price"><b data-shop-price-currency="true">{vipSelectedPriceItem && selectedVipAvailable ? `${priceAmountOnly(vipSelectedPriceItem, globalMethod)} ${methodLabel(globalMethod)}` : t("portal.browser_shop.unavailable")}</b><span className="efhc-shop-vip-buy-row"><small data-shop-vip-selection>{selectedVipEntry ? `#${selectedVipEntry.number}` : "—"}</small>{!purchaseBlocked && (canBuySelectedVip || canPromptVipSelection) ? <span className="efhc-shop-product-buy-action">{t("shop_ui.buy")}</span> : null}</span></span></button>
              </div>
              <div id="vipNumberChooser" className="efhc-shop-number-chooser" data-vip-inventory-count={vipNumberItems.length}>
                <div className="efhc-shop-number-chooser-head"><div><strong>{t("portal.browser_shop.vip_numbers_title")}</strong><small>{Math.min(vipNumberItems.length, VIP_NUMBER_PAGE)} {t("portal.browser_shop.vip_numbers_shown_suffix")}</small></div><input value={vipSearch} onChange={(event) => setVipSearch(event.target.value)} inputMode="numeric" maxLength={4} placeholder={t("portal.browser_shop.vip_number_search")} aria-label={t("portal.browser_shop.vip_number_search_aria")} /></div>
                <div className="efhc-shop-number-grid" role="listbox" aria-label={t("portal.browser_shop.vip_numbers_aria")}>{visibleVipNumbers.map((entry) => <button key={entry.number} type="button" role="option" aria-selected={selectedVipNumber === entry.number} disabled={!canChooseVipNumber || !methodAllowed(entry.item, globalMethod)} onClick={() => openVipNumberCheckout(entry)}>{entry.number}</button>)}</div>
                {!visibleVipNumbers.length ? <p className="efhc-shop-catalog-empty">{t("portal.browser_shop.vip_numbers_empty")}</p> : null}
              </div>
            </div>
          </section>
        </div> : null}

        {activeTab === "profile" ? <div className="efhc-shop-profile-orders" data-shop-profile-orders="inline">
          <section className="efhc-shop-account-panel" aria-labelledby="profileTitle" data-account-linked={accountLinked ? "true" : "false"} data-browser-shop-profile={accountLinked ? "connected" : "guest"} data-profile-global-id={linkedGlobalId || "none"} data-wallet-linked={walletLinked ? "true" : "false"}>
            <header>
              <span data-shop-account-status={accountLinked ? "linked" : "guest"}>{accountLinked ? t("portal.browser_shop.linked") : t("portal.browser_shop.guest")}</span>
              <h1 id="profileTitle">{t("portal.browser_shop.nav_profile")}</h1>
              <p>{t("portal.browser_shop.profile_detail")}</p>
            </header>
            <div className="efhc-shop-profile-grid">
              <article><small>{t("portal.browser_shop.name_label")}</small><strong>{username || "—"}</strong></article>
              <article><small>Global ID</small><strong>{linkedGlobalId || "—"}</strong></article>
              <article><small>{t("portal.browser_shop.main_balance_label")}</small><strong>{mainBalance} EFHCm</strong></article>
              <article><small>{t("portal.browser_shop.payment_wallet_label")}</small>{paymentWalletAddress ? <WalletAddressVerification address={paymentWalletAddress} walletApp={walletSession?.providerName} walletRegistry={walletRegistry} /> : <strong>{t("portal.browser_shop.not_connected")}</strong>}</article>
            </div>
            <div className="efhc-shop-profile-wallets">
              {(verifiedProfile?.wallets || []).map((wallet, index) => <article key={String(wallet.id)} data-wallet-public-label={String(wallet.id)}><WalletAddressVerification address={wallet.wallet_address} walletApp={wallet.wallet_app} walletRegistry={walletRegistry} label={wallet.is_primary ? t("portal.browser_shop.primary_wallet") : `${t("portal.browser_shop.additional_wallet")} ${index + 1}`} /></article>)}
              {!verifiedProfile?.wallets?.length ? <p className="efhc-shop-catalog-empty">{t("portal.browser_shop.linked_wallets_empty")}</p> : null}
            </div>
            <div className="efhc-shop-profile-actions">
              <Button onClick={openWebProfile}>{t(accountLinked ? "portal.browser_shop.open_web_profile" : "portal.browser_shop.login_or_create_profile")}</Button>
              {accountLinked && !token ? <Button onClick={() => void linkWebAccount()} disabled={accessKey.isPending}>{t("portal.browser_shop.connect_web_profile")}</Button> : null}

            </div>
          </section>
          <section className="efhc-shop-account-panel" aria-labelledby="ordersTitle"><header><h2 id="ordersTitle">{t("portal.browser_shop.nav_orders")}</h2><p>{t("portal.browser_shop.orders_detail")}</p></header><div className="efhc-shop-order-list">{journalOrders.slice(0, ordersVisibleCount).map((order) => { const vipMatch = String(order.sku || "").match(/_NUMBER_(\d{4})$/); const vipAny = /VIP.*(?:ANY|NFT)$/i.test(String(order.sku || "")); return <article key={String(order.id)} data-order-detail="true" data-order-detail-id={String(order.id)} tabIndex={0} role="button" onClick={(event) => openOrderDetail(order, event.currentTarget)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); openOrderDetail(order, event.currentTarget); } }}><div><strong>#{String(order.id)}{orderProductLabel(order.sku) ? ` · ${orderProductLabel(order.sku)}` : ""}</strong><small>{vipMatch ? `VIP NFT #${vipMatch[1]}` : vipAny ? t("portal.browser_shop.vip_number_admin_assigns") : new Date(order.created_at).toLocaleString(portugueseLocale ?? undefined)}</small></div><span>{orderStatusLabel(order.status, t)}</span></article>; })}{!journalOrders.length ? <p className="efhc-shop-catalog-empty">{t("portal.browser_shop.orders_empty")}</p> : null}</div>{ordersVisibleCount < journalOrders.length ? <div className="efhc-shop-profile-actions"><Button variant="secondary" onClick={() => setOrdersVisibleCount((count) => count + ORDERS_PAGE)}>{t("portal.browser_shop.show_more_20")}</Button></div> : null}</section>
        </div> : null}

      </div>

      {currencyChooserOpen && !currencySelectionLocked && !orderDetailOpen && !walletChooserOpen && !walletModalOpened ? (
        <div ref={currencyBackdropRef} className="efhc-shop-modal-backdrop" role="presentation"
          data-shop-currency-backdrop="true" onPointerDown={event => {
            if (event.target === event.currentTarget) setCurrencyChooserOpen(false);
          }}>
          <section ref={currencyDialogRef} id="shopCurrencyDialog" className="efhc-shop-wallet-modal efhc-shop-currency-modal"
            role="dialog" aria-modal="true" aria-labelledby="shopCurrencyTitle" tabIndex={-1}>
            <button type="button" className="efhc-shop-modal-close" onClick={() => setCurrencyChooserOpen(false)}
              aria-label={t("portal.browser_shop.close")}>×</button>
            <h2 id="shopCurrencyTitle">{t("portal.browser_shop.currency_label")}</h2>
            <div className="efhc-shop-currency-options" role="group" aria-labelledby="shopCurrencyTitle">
              {(["TON", "USDT", "EFHC"] as PayMethod[]).map(method => (
                <button type="button" key={method} data-shop-currency-choice={method}
                  aria-pressed={method === globalMethod} disabled={currencySelectionLocked}
                  onClick={() => { chooseGlobalMethod(method); setCurrencyChooserOpen(false); }}>
                  <span>{methodLabel(method)}</span><span aria-hidden="true">{method === globalMethod ? "✓" : ""}</span>
                </button>
              ))}
            </div>
          </section>
        </div>
      ) : null}
      {checkout ? <div ref={checkoutBackdropRef} className="efhc-shop-modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) cancelPendingWalletConnection(false); }}><section ref={checkoutDialogRef} className="efhc-shop-checkout-modal" role="dialog" aria-modal="true" aria-labelledby="checkoutTitle" aria-describedby={localError ? "checkoutSummary checkoutError" : localNotice ? "checkoutSummary checkoutNotice" : "checkoutSummary"} tabIndex={-1}><button ref={checkoutCloseButtonRef} className="efhc-shop-modal-close" type="button" disabled={busy} onClick={() => cancelPendingWalletConnection(false)} aria-label={t("portal.browser_shop.close")}>×</button><span>EFHC · {t("portal.browser_shop.checkout_label")}</span>{isCustomEfhcPackage(checkout.item) ? <label className="efhc-shop-exchange-title" id="checkoutTitle"><span>{t("portal.browser_shop.custom_exchange_title")}</span><input disabled={SHOP_PREPAYMENT_ENABLED && (prepared || prepaymentFenced || prepaymentPending)} data-shop-checkout-initial-focus inputMode="numeric" pattern="[0-9]*" value={customEfhcAmount} onChange={(event) => updateCustomExchangeAmount(event.target.value)} placeholder={t("portal.browser_shop.custom_amount_placeholder")} aria-label={t("portal.browser_shop.custom_amount_aria")} /></label> : <h2 id="checkoutTitle">{checkout.vipMode === "selected" ? `EFHC VIP NFT #${checkout.vipNumber}` : localized(checkout.item, "title", checkout.item.title)}</h2>}<div className="efhc-shop-checkout-summary" id="checkoutSummary">{isCustomEfhcPackage(checkout.item) ? <><div><small>{t("portal.browser_shop.custom_rate_label")}</small><strong>{customRateLabel(checkout.item, checkout.method)}</strong></div><div data-exchange-total="true"><small>{t("portal.browser_shop.custom_total_label")}</small><strong>{authoritativeAmountLabel ?? checkoutPriceLabel(checkout)}</strong></div></> : <div><small>{t("portal.browser_shop.price_label")}</small><strong>{authoritativeAmountLabel ?? checkoutPriceLabel(checkout)}</strong></div>}<div><small>{t("portal.browser_shop.profile_label")}</small><strong data-notification={!linkedGlobalId || undefined}>{linkedGlobalId ? `Global ID ${linkedGlobalId}` : t("portal.browser_shop.login_required")}</strong></div>{checkout.vipMode ? <div><small>{t("portal.browser_shop.delivery_label")}</small><strong>{checkout.vipMode === "selected" ? `${t("portal.browser_shop.number_prefix")} ${checkout.vipNumber}` : t("portal.browser_shop.vip_any_title")}</strong></div> : null}{itemType(checkout.item) !== "EFHC_PACKAGE" ? <div data-shop-nft-delivery-wallet="true"><small>{t("portal.browser_shop.delivery_label")} · {t("wallet.title")}</small>{deliveryWallets.length ? <Button variant="secondary" onClick={openDeliveryWalletChooser} disabled={busy || pendingWalletConnection || prepaymentPending || prepaymentFenced} data-shop-nft-delivery-choice="true" title={deliveryWalletAddress || undefined} style={{ overflowWrap: "anywhere", minWidth: 0 }}>{deliveryWalletAddress ? shortWalletAddress(deliveryWalletAddress) : t("portal.browser_shop.choose_wallet")}</Button> : <><strong className="is-wallet" style={{ overflowWrap: "anywhere" }}>{t("portal.browser_shop.not_connected")}</strong>{verifiedCheckoutOwner && bootstrap?.wallet_sync_url ? <Button variant="secondary" onClick={syncWallet}>{t("portal.browser_shop.open_sync")}</Button> : null}</>}</div> : null}{checkout.method !== "EFHC" ? <div data-shop-payment-payer-wallet="true"><small>{t("portal.browser_shop.payment_wallet_label")}</small>{paymentWalletAddress ? <WalletAddressVerification address={paymentWalletAddress} walletApp={walletSession?.providerName} walletRegistry={walletRegistry} /> : <strong>{t("portal.browser_shop.choose_ton_wallet")}</strong>}</div> : <div><small>{t("portal.browser_shop.debit_label")}</small><strong>EFHCb → EFHCm</strong></div>}</div>{localError ? <section id="checkoutError" className="efhc-shop-landing_notice is-error efhc-shop-checkout-error" role="alert"><div><strong>{t("common.error")}</strong><p>{localError}</p></div></section> : null}{localNotice && !localError ? <section id="checkoutNotice" className="efhc-shop-landing_notice" role="status"><strong>{localNotice}</strong></section> : null}{checkout.method !== "EFHC" ? <BrowserShopPreSignChecklist asset={checkout.method} amount={authoritativeAmountLabel ?? checkoutPriceLabel(checkout)} ready={verifiedCheckoutOwner && paymentSessionReady && !busy && !purchaseBlocked} /> : null}{checkout.method !== "EFHC" ? <div data-shop-payment-wallets="true">{deliveryWallets.map(wallet => <WalletAddressVerification key={String(wallet.id)} address={wallet.wallet_address} walletApp={wallet.wallet_app} walletRegistry={walletRegistry} label={wallet.is_primary ? t("portal.browser_shop.primary_wallet") : t("portal.browser_shop.additional_wallet")} selection={{onSelect: () => chooseStoredPaymentWallet(wallet.wallet_address, checkout), disabled: busy || walletRestoreWaiting, pressed: payerChoice?.owner === scopedShopOwner && sameTonAddress(payerChoice.address, wallet.wallet_address)}} />)}<Button variant="secondary" onClick={() => void openWalletChooser(checkout)} disabled={busy || purchaseBlocked || !walletTransportReady || walletRestoreWaiting || pendingWalletConnection}>{t("wallet.connect_button")}</Button></div> : null}{paymentRecoveryRequired ? <Button variant="secondary" disabled={bootstrapQ.isFetching} onClick={() => void refreshPaymentRecovery()}>{t("common.refresh")}</Button> : null}{SHOP_PREPAYMENT_ENABLED && prepared && !prepaymentFenced ? <Button variant="secondary" disabled={prepaymentPending} onClick={() => void cancelPreparedCheckout()}>{t("common.cancel")}</Button> : null}{SHOP_PREPAYMENT_ENABLED && prepayment.session && (!prepared || prepaymentFenced) && !prepaymentFinished ? <Button variant="secondary" disabled={prepaymentPending} onClick={() => { void prepayment.run("status").catch(() => setLocalError(t("portal.browser_shop.active_intent_error"))); }}>{t("common.refresh")}</Button> : null}<Button onClick={() => void payCheckout()} disabled={busy || purchaseBlocked || walletRestoreWaiting || Boolean(pendingWalletConnection) || !isCanonicalCheckout(checkout) || (SHOP_PREPAYMENT_ENABLED && (prepaymentPending || prepaymentFenced || reviewPresentForAnotherSelection || (!!token && !scopedShopOwner))) || !methodAllowed(checkout.item, checkout.method) || (isCustomEfhcPackage(checkout.item) && !checkout.customEfhcAmountD8)}>{t(walletRestoreWaiting || pendingWalletConnection ? "wallet.connection_waiting" : SHOP_PREPAYMENT_ENABLED && !prepared ? "onboarding.next" : "portal.browser_shop.pay_button")}</Button></section></div> : null}
      {walletChooserOpen && checkout && verifiedCheckoutOwner && itemType(checkout.item) !== "EFHC_PACKAGE" ? <div ref={walletChooserBackdropRef} className="efhc-shop-modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) closeWalletChooser(); }}><section ref={walletChooserDialogRef} className="efhc-shop-wallet-modal" data-shop-nft-delivery-wallet-picker="true" role="dialog" aria-modal="true" aria-labelledby="walletChooserTitle" tabIndex={-1}><button ref={walletChooserCloseButtonRef} className="efhc-shop-modal-close" type="button" onClick={closeWalletChooser} aria-label={t("portal.browser_shop.close")}>×</button><span>EFHC</span><h2 id="walletChooserTitle">{t("portal.browser_shop.wallet_address_chooser_title")}</h2><div className="efhc-shop-wallet-list">{deliveryWallets.map((wallet, index) => <WalletAddressVerification key={String(wallet.id)} address={wallet.wallet_address} walletApp={wallet.wallet_app} walletRegistry={walletRegistry} label={wallet.is_primary ? t("portal.browser_shop.primary_wallet") : `${t("portal.browser_shop.additional_wallet")} ${index + 1}`} selection={{onSelect: () => chooseDeliveryWallet(wallet.wallet_address), pressed: sameTonAddress(wallet.wallet_address, deliveryWalletAddress), linkedWalletId: String(wallet.id)}} />)}</div></section></div> : null}

      {selectedOrder ? <div ref={orderDetailBackdropRef} className="efhc-shop-modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) closeOrderDetail(); }}><section ref={orderDetailDialogRef} className="efhc-shop-order-modal" role="dialog" aria-modal="true" aria-labelledby="orderDetailTitle" tabIndex={-1}><button ref={orderDetailCloseButtonRef} className="efhc-shop-modal-close" type="button" onClick={closeOrderDetail} aria-label={t("portal.browser_shop.close")}>×</button><span>EFHC · {t("portal.browser_shop.order_details_title")}</span><h2 id="orderDetailTitle">{t("portal.browser_shop.order_id_label")} #{String(selectedOrder.id)}</h2>{orderProductLabel(selectedOrder.sku) ? <p className="efhc-shop-order-product">{orderProductLabel(selectedOrder.sku)}</p> : null}<div className="efhc-shop-order-detail-grid"><div><small>{t("portal.browser_shop.order_id_label")}</small><strong>{String(selectedOrder.id)}</strong></div><div><small>{t("portal.browser_shop.status_label")}</small><strong>{orderStatusLabel(selectedOrder.status, t)}</strong></div><div><small>Global ID</small><strong>{selectedOrder.global_id}</strong></div><div><small>{t("portal.browser_shop.payment_method_title")}</small><strong>{displayCoinSymbol(selectedOrder.payment_method) || "—"}</strong></div><div><small>{t("portal.browser_shop.price_label")}</small><strong>{selectedOrder.expected_amount || "—"}</strong></div><div><small>{t("portal.browser_shop.paid_at_label")}</small><strong>{selectedOrder.paid_at ? new Date(selectedOrder.paid_at).toLocaleString(portugueseLocale ?? undefined) : "—"}</strong></div>{selectedOrder.tx_hash ? <div><small>{t("portal.browser_shop.tx_hash_label")}</small><code>{selectedOrder.tx_hash}</code></div> : null}<div><small>{t("portal.browser_shop.created_label")}</small><strong>{new Date(selectedOrder.created_at).toLocaleString(portugueseLocale ?? undefined)}</strong></div><div><small>{t("portal.browser_shop.updated_label")}</small><strong>{new Date(selectedOrder.updated_at).toLocaleString(portugueseLocale ?? undefined)}</strong></div></div>{selectedOrder.type === "NFT" && ["APPROVED", "FULFILLED", "ISSUED", "REJECTED"].includes(selectedOrder.status) ? <p className="efhc-shop-landing_notice">{t(selectedOrder.status === "REJECTED" ? "portal.browser_shop.vip_delivery_rejected" : "portal.browser_shop.vip_delivery_issued")}</p> : null}</section></div> : null}

      <style jsx>{`
        .efhc-shop-catalog-toolbar[data-shop-nav-layout="compact-row"] {
          display: grid;
          grid-template-columns: repeat(3,minmax(0,1fr));
          align-items: stretch;
          gap: .28rem;
        }
        .efhc-shop-catalog-toolbar[data-shop-nav-layout="compact-row"] > .efhc-shop-catalog-tabs {
          display: grid;
          grid-template-columns: repeat(2,minmax(0,1fr));
          grid-column: span 2;
          align-items: stretch;
          min-inline-size: 0;
          gap: .28rem;
        }
        .efhc-shop-catalog-tabs > button,
        .efhc-shop-currency-select {
          box-sizing: border-box;
          min-height: 2.35rem;
          min-width: 0;
          width: 100%;
          max-inline-size: 100%;
          align-self: stretch;
          border: 1px solid var(--shop-line);
          border-radius: .72rem;
          background: var(--shop-soft);
          color: var(--shop-ink);
          padding: .4rem .24rem;
          font-size: clamp(.63rem,2.7vw,.85rem);
          font-weight: 700;
          line-height: 1.2;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
          text-align: center;
          cursor: pointer;
        }
        .efhc-shop-currency-select { display: grid; grid-template-columns: 1fr auto; align-items: center; gap: .2rem; }
        .efhc-shop-currency-select:is(:hover,:active,:focus,:disabled) { border-color: var(--shop-line); }
        .efhc-shop-currency-select:disabled { cursor: not-allowed; }
        .efhc-shop-currency-select > span:first-child { min-width: 0; overflow: hidden; text-overflow: ellipsis; padding-inline-start: .65rem; }
        .efhc-shop-currency-select > span:last-child { padding-inline-end: .3rem; }
        .efhc-shop-currency-modal { width: min(100%, 19rem); gap: .65rem; }
        .efhc-shop-currency-modal > h2 { font-size: 1.05rem; min-height: 2rem; display: flex; align-items: center; }
        .efhc-shop-currency-options { display: grid; gap: .45rem; }
        .efhc-shop-currency-options > button {
          display: grid; grid-template-columns: 1fr 1.1rem; align-items: center;
          min-height: 2.5rem; width: 100%; min-width: 0; padding: .5rem .75rem;
          border: 1px solid var(--shop-line); border-radius: .72rem;
          background: var(--shop-soft); color: var(--shop-ink);
          text-align: center; font: inherit; cursor: pointer;
        }
        .efhc-shop-currency-options > button > span:first-child { padding-inline-start: 1.1rem; }
        .efhc-shop-currency-options > button[aria-pressed="true"] > span:last-child { color: var(--shop-accent); }
        .efhc-shop-currency-options > button:focus-visible, .efhc-shop-currency-select:focus-visible {
          outline: 2px solid var(--shop-accent); outline-offset: 2px;
        }
        .efhc-shop-profile-orders { display: grid; gap: .65rem; margin-top: .65rem; }
        .efhc-shop-profile-orders > .efhc-shop-account-panel {
          gap: .55rem;
          margin-top: 0;
          padding: .75rem;
          border-radius: .9rem;
        }
        .efhc-shop-profile-orders .efhc-shop-account-panel > header { gap: .2rem; padding-bottom: .45rem; }
        .efhc-shop-profile-orders .efhc-shop-account-panel > header > :is(h1,h2) {
          font-size: 1.15rem;
          line-height: 1.25;
          margin: 0;
        }
        .efhc-shop-profile-orders .efhc-shop-account-panel > header > p { font-size: .74rem; line-height: 1.35; }
        .efhc-shop-profile-orders .efhc-shop-profile-grid { gap: .35rem; }
        [data-shop-payment-wallets] {
          display: grid;
          gap: .35rem;
        }
        [data-shop-payment-wallets] :global([data-wallet-identity]),
        [data-shop-account-linked-wallets] :global([data-wallet-identity]) {
          width: 100%;
          padding: .45rem .55rem;
          border: 1px solid var(--shop-line);
          border-radius: .65rem;
          background: var(--shop-product);
        }
        [data-shop-payment-wallets] :global([data-wallet-identity][data-active="true"]),
        [data-shop-account-linked-wallets] :global([data-wallet-identity][data-active="true"]) {
          background: var(--shop-active);
        }
        [data-shop-payment-payer-wallet] :global([data-wallet-identity]) {
          flex: 1 1 auto;
        }
        .efhc-shop-profile-orders .efhc-shop-profile-grid article { padding: .5rem; gap: .14rem; min-inline-size: 0; }
        .efhc-shop-profile-orders .efhc-shop-profile-wallets,
        .efhc-shop-profile-orders .efhc-shop-order-list { gap: .35rem; }
        .efhc-shop-profile-orders :is(.efhc-shop-profile-wallets,.efhc-shop-order-list) article {
          padding: .48rem .55rem;
          gap: .45rem;
          border-radius: .65rem;
          align-items: center;
          flex-direction: row;
        }
        .efhc-shop-profile-orders .efhc-shop-order-list article > span {
          max-inline-size: 45%;
          overflow-wrap: anywhere;
          text-align: right;
        }
        .efhc-shop-profile-orders .efhc-shop-profile-actions { gap: .35rem; }
        @media (max-width: 900px) {
          .efhc-shop-profile-orders .efhc-shop-profile-grid { grid-template-columns: repeat(2,minmax(0,1fr)); }
        }
        .efhc-shop-order-product,
        .efhc-shop-catalog-heading-copy > :is(h1,h2,p),
        .efhc-shop-account-panel > header > :is(h1,p),
        .efhc-shop-number-chooser-head > div,
        .efhc-shop-number-actions > div {
          min-inline-size: 0;
          overflow-wrap: anywhere;
        }
        @media (max-width: 520px) {
          .efhc-shop-catalog-tabs > button,
          .efhc-shop-product-copy > :is(strong,small),
          .efhc-shop-product-price > :is(small,b),
          .efhc-shop-checkout-summary > div > :is(small,strong),
          .efhc-shop-exchange-title > span {
            min-inline-size: 0;
            white-space: normal;
            overflow-wrap: anywhere;
            line-height: 1.3;
          }
          .efhc-shop-checkout-summary > div {
            gap: .5rem;
          }
          .efhc-shop-number-chooser-head > input,
          .efhc-shop-exchange-title > input {
            box-sizing: border-box;
            min-inline-size: 0;
            max-inline-size: 100%;
          }
        }
        .efhc-shop-checkout-modal > .efhc-shop-checkout-summary {
          border-block-color: inherit;
        }
        .efhc-shop-checkout-modal > :global(.efhc-browser-shop-presign) {
          border-color: inherit;
        }
        section.efhc-shop-checkout-modal[role="dialog"] > .efhc-shop-modal-close {
          min-inline-size: 44px;
          min-block-size: 44px;
          border: 0;
          box-shadow: none;
          background: transparent;
        }
        .efhc-shop-checkout-modal > .efhc-shop-modal-close:focus-visible {
          outline: 1px solid currentColor;
          outline-offset: 2px;
        }
        .efhc-shop-checkout-modal > :is(h2,.efhc-shop-exchange-title) {
          padding-inline-end: 2.75rem;
        }
        .efhc-shop-product-price > small:first-child {
          order: -2;
        }
        :global(.efhc-browser-shop-landing .efhc-shop-product-price > b[data-shop-price-currency="true"]) {
          white-space: nowrap !important;
          overflow-wrap: normal;
          order: -2;
        }
        /* Reference markup is returned by a helper, outside the styled-jsx scope.
           Explicitly scope the global selectors to the Browser Shop root. */
        :global(.efhc-browser-shop-landing .efhc-shop-product-price > b) {
          font-size: 16px;
          line-height: 1.3;
          font-weight: 700;
        }
        :global(.efhc-browser-shop-landing .efhc-shop-product-price > .efhc-shop-reference-price) {
          order: -1;
          min-inline-size: 0;
          max-inline-size: 100%;
          white-space: normal;
          overflow-wrap: anywhere;
        }
        :global(.efhc-browser-shop-landing .efhc-shop-product-price > .efhc-shop-reference-price s) {
          text-decoration: line-through;
        }
        :global(.efhc-browser-shop-landing .efhc-shop-product-price > .efhc-shop-reference-price > .efhc-shop-discount) {
          margin-inline-start: .3rem;
          white-space: nowrap;
          font-size: 12px;
          font-weight: 400;
        }
        .efhc-shop-catalog-view-toggle {
          display: flex;
          justify-content: flex-end;
          gap: .35rem;
          align-items: center;
          min-inline-size: 0;
        }
        .efhc-shop-catalog-view-toggle button {
          display: inline-grid;
          place-items: center;
          min-inline-size: 44px;
          min-block-size: 44px;
          padding: .38rem;
          border: 1px solid var(--shop-line);
          border-radius: .55rem;
          color: var(--shop-ink);
          background: var(--shop-card);
        }
        .efhc-shop-catalog-view-toggle button[aria-pressed="true"] {
          border-color: var(--shop-active-border);
          background: var(--shop-active);
        }
        .efhc-shop-catalog-view-toggle button:focus-visible {
          outline: 1px solid var(--shop-accent);
          outline-offset: 2px;
        }
        .efhc-shop-catalog-view-toggle svg {
          inline-size: 1.3rem;
          block-size: 1.3rem;
        }
        .efhc-shop-text-products[data-shop-catalog-view="list"] {
          grid-template-columns: minmax(0, 1fr);
          grid-template-rows: none;
          grid-auto-flow: row;
        }
        .efhc-shop-text-products[data-shop-catalog-view="list"] > .efhc-shop-text-product {
          grid-template-columns: minmax(0, 1fr) minmax(0, 42%);
          min-block-size: 4.2rem;
          height: auto;
          gap: .55rem;
          padding: .62rem .68rem;
        }
        .efhc-shop-text-products[data-shop-catalog-view="list"] .efhc-shop-product-price {
          min-inline-size: 0;
          border-top: none;
          padding-top: 0;
          text-align: end;
        }
        .efhc-shop-text-products[data-shop-catalog-view="list"] .efhc-shop-package-thumb {
          inline-size: 2.3rem;
          block-size: 2.3rem;
          flex: 0 0 auto;
        }
        .efhc-shop-text-products[data-shop-catalog-view] .efhc-shop-product-price :is(small,b:not([data-shop-price-currency])) {
          white-space: normal !important;
          overflow-wrap: anywhere;
        }
        @media (max-width: 720px) {
          .efhc-shop-text-products[data-shop-catalog-view="grid"] {
            grid-template-columns: repeat(2, minmax(0, 1fr));
            grid-template-rows: none;
            grid-auto-flow: row;
            grid-auto-rows: 1fr;
          }
          .efhc-shop-text-products[data-shop-catalog-view="grid"] > .efhc-shop-text-product {
            grid-template-columns: minmax(0, 1fr);
            grid-template-rows: auto 1fr;
            align-items: start;
            height: 100%;
            padding: .66rem;
            gap: .5rem;
          }
          .efhc-shop-text-products[data-shop-catalog-view="grid"] .efhc-shop-product-main {
            flex-direction: column;
            align-items: flex-start;
            gap: .4rem;
          }
          .efhc-shop-text-products[data-shop-catalog-view="grid"] .efhc-shop-package-thumb {
            inline-size: 2.3rem;
            block-size: 2.3rem;
          }
          .efhc-shop-text-products[data-shop-catalog-view="grid"] .efhc-shop-product-price {
            min-inline-size: 0;
            border-top: 1px solid var(--shop-line);
            padding-top: .4rem;
            text-align: start;
            align-self: end;
          }
        }
        .efhc-shop-vip-modes {
          grid-auto-rows: 1fr;
        }
        .efhc-shop-vip-buy-row {
          display: flex;
          align-items: center;
          justify-content: flex-end;
          gap: .45rem;
          min-inline-size: 0;
        }
        .efhc-shop-text-product {
          --shop-buy-card-frame: var(--shop-line);
        }
        .efhc-shop-text-product:not([data-shop-vip-empty="true"]):hover:not(:disabled) {
          --shop-buy-card-frame: #d0ad00;
        }
        :global(.efhc-shop-site[data-shop-theme="dark"]) .efhc-shop-text-product:not([data-shop-vip-empty="true"]):hover:not(:disabled) {
          --shop-buy-card-frame: var(--efhc-color-border-strong);
        }
        .efhc-shop-text-product[data-shop-vip-empty="true"]:hover:not(:disabled) {
          background: var(--shop-card);
          border-color: var(--shop-buy-card-frame);
          transform: none;
        }
        :global(.efhc-shop-site[data-shop-theme="dark"]) .efhc-shop-text-product[data-shop-vip-empty="true"]:hover:not(:disabled) {
          background: var(--efhc-color-inset);
          border-color: var(--shop-buy-card-frame);
        }
        .efhc-shop-product-buy-action {
          justify-self: end;
          border-radius: .38rem;
          border: 1px solid var(--shop-buy-card-frame);
          background: transparent;
          color: var(--shop-ink, #121212);
          padding: .14rem .42rem;
          font-size: .7rem;
          font-weight: 800;
          line-height: 1.25;
          white-space: nowrap;
        }
        :global(.efhc-shop-site[data-shop-theme="dark"]) .efhc-shop-product-buy-action {
          color: #fff;
        }
        .efhc-shop-text-product[data-shop-vip-empty="true"] .efhc-shop-product-buy-action,
        :global(.efhc-shop-site[data-shop-theme="dark"]) .efhc-shop-text-product[data-shop-vip-empty="true"] .efhc-shop-product-buy-action {
          color: var(--shop-muted);
        }
        .efhc-shop-text-product[data-shop-vip-frame="true"] {
          animation: shop-vip-frame 280ms ease-out;
        }
        @keyframes shop-vip-frame {
          from { box-shadow: inset 0 0 0 2px var(--efhc-color-border-strong, #d0ad00); }
          to { box-shadow: inset 0 0 0 2px transparent; }
        }
        @media (prefers-reduced-motion: reduce) {
          .efhc-shop-text-product[data-shop-vip-frame="true"] {
            animation-timing-function: steps(1, end);
          }
        }
      `}</style>
    </main>
  );
}
