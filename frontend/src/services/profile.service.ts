import { z } from "zod";

import { apiRequest } from "../lib/api";
import { transportRawRequest } from "../data/transport";
import { getAuthAuthorizationHeader, getAuthSessionRevision } from "../lib/auth-session";
import { journalExportErrorCode, preparedDownloadUrl, runPreparedDownload, verifyPreparedResponseOrigin } from "../lib/preparedFileDownload";
import { parseGlobalId } from "../types/identity";
import type { DbId } from "../types/db-id";
import { dbIdSchema } from "../lib/api/db-id";
import { newIdempotencyKey } from "../lib/idempotency";

export const walletItemSchema = z.object({
  id: dbIdSchema,
  wallet_address: z.string().min(1),
  // Internal transport/history metadata only. Never use as bound-address UI identity.
  wallet_app: z.string().nullable().optional().transform((value) => value ?? null),
  is_primary: z.boolean(),
  is_active: z.boolean(),
  proof_verified: z.boolean(),
  is_project_test: z.boolean().optional().default(false),
  created_at: z.string().nullable().optional().transform(
    (value) => value ?? "",
  ),
});

export const walletsMeSchema = z.object({
  is_connected: z.boolean(),
  wallets: z.array(walletItemSchema),
});

export const balanceHistoryItemSchema = z.object({
  id: dbIdSchema,
  amount_efhc: z.string().min(1),
  direction: z.enum(["credit", "debit"]),
  balance_type: z.enum(["main", "bonus"]),
  reason: z.string().min(1),
  created_at: z.string().min(1),
});

export const balanceHistoryPageSchema = z.object({
  items: z.array(balanceHistoryItemSchema),
  next_cursor: z.string().nullable(),
});

export const withdrawHistoryItemSchema = z.object({
  id: dbIdSchema,
  global_id: z.string().transform((value) => parseGlobalId(value)),
  amount: z.string().min(1),
  status: z.string().min(1),
  created_at: z.string().min(1),
  updated_at: z.string().min(1),
});

export const withdrawHistoryPageSchema = z.object({
  items: z.array(withdrawHistoryItemSchema),
  next_cursor: z.string().nullable(),
});

export const exchangeHistoryItemSchema = z.object({
  id: dbIdSchema,
  created_at: z.string().min(1),
  amount_kwh: z.string().min(1),
  amount_efhc: z.string().min(1),
  reason: z.string().min(1),
});

export const exchangeHistoryPageSchema = z.object({
  items: z.array(exchangeHistoryItemSchema),
  next_cursor: z.string().nullable(),
});

export const profilePhotoSourceSchema = z.object({
  provider: z.string().min(1),
  avatar_url: z.string().url().refine((value) => value.startsWith("https://")),
  is_primary: z.boolean().optional().default(false),
});

export const profilePhotoSourcesSchema = z.object({
  items: z.array(profilePhotoSourceSchema),
});

export type WalletItem = z.infer<typeof walletItemSchema>;
export type WalletsMeOut = z.infer<typeof walletsMeSchema>;
export type BalanceHistoryItem = z.infer<
  typeof balanceHistoryItemSchema
>;
export type BalanceHistoryPage = z.infer<
  typeof balanceHistoryPageSchema
>;
export type WithdrawHistoryItem = z.infer<
  typeof withdrawHistoryItemSchema
>;
export type WithdrawHistoryPage = z.infer<
  typeof withdrawHistoryPageSchema
>;
export type ExchangeHistoryItem = z.infer<
  typeof exchangeHistoryItemSchema
>;
export type ExchangeHistoryPage = z.infer<
  typeof exchangeHistoryPageSchema
>;
export type ProfilePhotoSource = z.infer<typeof profilePhotoSourceSchema>;
export type ProfilePhotoSources = z.infer<typeof profilePhotoSourcesSchema>;

export async function getProfilePhotoSources(
  signal?: AbortSignal,
): Promise<ProfilePhotoSources> {
  const raw = await apiRequest<unknown>("/auth/profile-photos", "GET", { signal });
  return profilePhotoSourcesSchema.parse(raw);
}

export async function makePrimaryWallet(
  walletId: DbId,
): Promise<unknown> {
  return await apiRequest<unknown>(
    `/wallets/${walletId}/make-primary`,
    "POST",
  );
}

export async function deleteWallet(
  walletId: DbId,
): Promise<unknown> {
  return await apiRequest<unknown>(
    `/wallets/${walletId}`,
    "DELETE",
  );
}

export async function getProfileWallets<
  T = WalletsMeOut,
>(signal?: AbortSignal): Promise<T> {
  const raw = await apiRequest<unknown>("/wallets/me", "GET", {
    signal,
  });
  return walletsMeSchema.parse(raw) as T;
}

export async function getProfileBalanceHistoryPage(args?: {
  cursor?: string | null;
  limit?: number;
  signal?: AbortSignal;
}): Promise<BalanceHistoryPage> {
  const query = new URLSearchParams();
  query.set("limit", String(args?.limit ?? 20));
  if (args?.cursor) query.set("cursor", args.cursor);
  const raw = await apiRequest<unknown>(
    `/wallets/balance-history?${query.toString()}`,
    "GET",
    { signal: args?.signal },
  );
  return balanceHistoryPageSchema.parse(raw);
}


export async function getProfileExchangeHistoryPage(args?: {
  cursor?: string | null;
  limit?: number;
  signal?: AbortSignal;
}): Promise<ExchangeHistoryPage> {
  const query = new URLSearchParams();
  query.set("limit", String(args?.limit ?? 50));
  if (args?.cursor) query.set("cursor", args.cursor);
  const raw = await apiRequest<unknown>(
    `/exchange/history?${query.toString()}`,
    "GET",
    { signal: args?.signal },
  );
  return exchangeHistoryPageSchema.parse(raw);
}

export async function getProfileWithdrawHistoryPage(args?: {
  cursor?: string | null;
  limit?: number;
  signal?: AbortSignal;
}): Promise<WithdrawHistoryPage> {
  const query = new URLSearchParams();
  query.set("limit", String(args?.limit ?? 20));
  if (args?.cursor) query.set("cursor", args.cursor);
  const raw = await apiRequest<unknown>(
    `/withdraw/list/me?${query.toString()}`,
    "GET",
    { signal: args?.signal },
  );
  return withdrawHistoryPageSchema.parse(raw);
}

const PROFILE_EXPORT_MAX_PAGES = 5000;

async function readAllCursorPages<T extends { next_cursor: string | null }>(
  readPage: (cursor: string | null) => Promise<T>,
  readItems: (page: T) => unknown[],
): Promise<unknown[]> {
  const out: unknown[] = [];
  const seen = new Set<string>();
  let cursor: string | null = null;
  for (let pageIndex = 0; pageIndex < PROFILE_EXPORT_MAX_PAGES; pageIndex += 1) {
    const page = await readPage(cursor);
    out.push(...readItems(page));
    const next = page.next_cursor || null;
    if (!next) return out;
    if (seen.has(next)) throw new Error("profile_export_cursor_loop");
    seen.add(next);
    cursor = next;
  }
  throw new Error("profile_export_page_limit");
}

function csvSafeCell(value: unknown): string {
  const raw = value === null || value === undefined ? "" : String(value);
  const protectedValue = /^[=+\-@]/.test(raw) ? `'${raw}` : raw;
  return `"${protectedValue.replace(/"/g, '""')}"`;
}

function csvRow(values: unknown[]): string {
  return values.map(csvSafeCell).join(",");
}

export async function downloadProfileOperationsCsv(args: {
  totalBalance: string;
  mainBalance: string;
  bonusBalance: string;
}): Promise<{ ledger: number; exchanges: number; withdrawals: number }> {
  const [ledgerRaw, exchangesRaw, withdrawalsRaw] = await Promise.all([
    readAllCursorPages(
      (cursor) => getProfileBalanceHistoryPage({ cursor, limit: 100 }),
      (page) => page.items,
    ),
    readAllCursorPages(
      (cursor) => getProfileExchangeHistoryPage({ cursor, limit: 200 }),
      (page) => page.items,
    ),
    readAllCursorPages(
      (cursor) => getProfileWithdrawHistoryPage({ cursor, limit: 100 }),
      (page) => page.items,
    ),
  ]);

  const ledger = ledgerRaw as BalanceHistoryItem[];
  const exchanges = exchangesRaw as ExchangeHistoryItem[];
  const withdrawals = withdrawalsRaw as WithdrawHistoryItem[];
  const exportedAt = new Date().toISOString();

  const rows: unknown[][] = [
    [
      "record_type",
      "created_at",
      "id",
      "direction",
      "balance_type",
      "amount_efhc",
      "amount_kwh",
      "reason",
      "status",
    ],
    ["balance_snapshot", exportedAt, "", "", "total", args.totalBalance, "", "current_balance", ""],
    ["balance_snapshot", exportedAt, "", "", "main", args.mainBalance, "", "current_balance", ""],
    ["balance_snapshot", exportedAt, "", "", "bonus", args.bonusBalance, "", "current_balance", ""],
    ...ledger.map((item) => [
      "balance_ledger",
      item.created_at,
      item.id,
      item.direction,
      item.balance_type,
      item.amount_efhc,
      "",
      item.reason,
      "",
    ]),
    ...exchanges.map((item) => [
      "exchange",
      item.created_at,
      item.id,
      "credit",
      "main",
      item.amount_efhc,
      item.amount_kwh,
      item.reason,
      "",
    ]),
    ...withdrawals.map((item) => [
      "withdraw_request",
      item.created_at,
      item.id,
      "",
      "main",
      item.amount,
      "",
      "withdraw_request",
      item.status,
    ]),
  ];

  const csv = "\uFEFF" + rows.map(csvRow).join("\r\n") + "\r\n";
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  try {
    const anchor = document.createElement("a");
    const day = exportedAt.slice(0, 10);
    anchor.href = url;
    anchor.download = `EFHC_operations_${day}.csv`;
    anchor.rel = "noopener";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(url), 0);
  }

  return {
    ledger: ledger.length,
    exchanges: exchanges.length,
    withdrawals: withdrawals.length,
  };
}

export const profileHistoryItemSchema = z.object({
  id: dbIdSchema,
  source: z.string().min(1),
  kind: z.string().min(1),
  occurred_at: z.string().min(1),
  executed_at: z.string().min(1).nullable().optional(),
  panel_public_id: z.string().nullable().optional(),
  status: z.string().nullable(),
  direction: z.string().nullable(),
  balance_type: z.string().nullable(),
  amount_efhc: z.string().nullable(),
  amount_asset: z.string().nullable(),
  asset: z.string().nullable(),
  reason: z.string().nullable(),
});

export const profileHistoryPageSchema = z.object({
  items: z.array(profileHistoryItemSchema).max(50),
  next_cursor: z.string().nullable(),
  page_size: z.literal(50),
});

export type ProfileHistoryItem = z.infer<typeof profileHistoryItemSchema>;
export type ProfileHistoryPage = z.infer<typeof profileHistoryPageSchema>;

export async function getUnifiedProfileHistoryPage(args?: {
  cursor?: string | null;
  signal?: AbortSignal;
}): Promise<ProfileHistoryPage> {
  const query = new URLSearchParams();
  if (args?.cursor) query.set("cursor", args.cursor);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  const raw = await apiRequest<unknown>(
    `/profile/history${suffix}`,
    "GET",
    { signal: args?.signal },
  );
  return profileHistoryPageSchema.parse(raw);
}

export type ProfileHistoryExportCategory = "all" | "purchases" | "exchange" | "withdraw" | "bonuses" | "panels";

const profileExportGrantSchema = z.object({
  ticket: z.string().regex(/^[A-Za-z0-9_-]{43}$/).optional(),
  delivery: z.literal("telegram").optional(),
  paid: z.boolean().optional(),
  filename: z.string().regex(/^EFHC_[a-z]+_\d{4}-\d{2}-\d{2}\.(csv(?:\.zip)?|xlsx)$/),
});

export type JournalExportConfirm = (nextFreeAt: string) => Promise<boolean>;
const profileExportPolicySchema = z.object({
  free: z.boolean(), amount_efhc: z.enum(["0.00000000", "1.00000000"]),
  next_free_at: z.string().datetime({offset:true}).nullable(),
});

export async function downloadProfileHistoryExport(
  format: "csv" | "xlsx",
  category: ProfileHistoryExportCategory,
  confirmPayment?: JournalExportConfirm,
  onPaidGrant?: () => void,
): Promise<ProfileDownloadOutcome> {
  const actor = getAuthAuthorizationHeader();
  const revision = getAuthSessionRevision();
  if (!actor) throw new Error("profile_history_export_auth_required");
  const current = () => getAuthAuthorizationHeader() === actor && getAuthSessionRevision() === revision;
  const policyResponse = await transportRawRequest("/profile/history/export-policy", "GET", { beforeSend: current });
  if (!current()) return "session_changed";
  if (!policyResponse.ok) throw new Error("profile_history_export_failed");
  const policy = profileExportPolicySchema.parse(await policyResponse.json());
  if (policy.free !== (policy.amount_efhc === "0.00000000") ||
      (!policy.free && !policy.next_free_at)) throw new Error("FILE_DOWNLOAD_GRANT_INVALID");
  let pay = false;
  if (!policy.free) {
    if (!confirmPayment || !policy.next_free_at || !await confirmPayment(policy.next_free_at)) return "cancelled";
    if (!current()) return "session_changed";
    pay = true;
  }
  return runPreparedDownload(`user:${category}:${format}`, current, async (delivery) => {
    const query = new URLSearchParams({ category, format, delivery, pay: String(pay) });
    const response = await transportRawRequest(
      `/profile/history/export-ticket?${query.toString()}`, "POST", { beforeSend: current,
        ...(pay ? { idempotencyKey: newIdempotencyKey() } : {}) },
    );
    if (!current()) return null;
    if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) {
      const failure = await response.json().catch(() => null);
      throw new Error(journalExportErrorCode(failure?.detail?.code ?? failure?.detail) ?? "profile_history_export_failed");
    }
    const parsed = profileExportGrantSchema.safeParse(await response.json());
    if (!parsed.success) throw new Error("FILE_DOWNLOAD_GRANT_INVALID");
    const grant = parsed.data;
    if (!current()) return null;
    if (!grant.filename.startsWith(`EFHC_${category}_`) ||
        !(grant.filename.endsWith(`.${format}`) || (format === "csv" && grant.filename.endsWith(".csv.zip")))) {
      throw new Error("profile_history_export_invalid_filename");
    }
    verifyPreparedResponseOrigin(response.url, "/api/profile/history/export-ticket", "profile_history_export_invalid_origin");
    const signalPaidGrant = () => {
      if (pay && grant.paid === true && current()) {
        try { onPaidGrant?.(); } catch { /* Confirmed grant remains valid. */ }
      }
    };
    if (delivery === "telegram" && grant.delivery === "telegram" && !grant.ticket) {
      signalPaidGrant();
      return { telegram: true as const, filename: grant.filename };
    }
    if (delivery !== "browser" || grant.delivery || !grant.ticket) throw new Error("FILE_DOWNLOAD_GRANT_INVALID");
    const url = preparedDownloadUrl(response.url, "/api/profile/history/export-ticket",
      grant.ticket, "profile_history_export_invalid_origin");
    signalPaidGrant();
    return { url, filename: grant.filename };
  });
}

export type ProfileDownloadOutcome = "requested" | "telegram_sent" | "cancelled" | "unknown" | "busy" | "session_changed";
