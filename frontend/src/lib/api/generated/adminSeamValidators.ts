// AUTO-GENERATED FILE. DO NOT EDIT MANUALLY.
// Checked-in generated contract artifact; historical generator removed from current HEAD.

import { z } from "zod";
import { dbIdSchema } from "../db-id";

export const AdminBankBalanceResponseSchema = z.object({
  bank_name: z.string(),
  efhc_main: z.string(),
});

export const AdminBankMutationRequestSchema = z.object({
  amount: z.string().min(1),
  reason: z.string(),
});

export const AdminBankMutationResponseSchema = z.object({
  ok: z.boolean(),
  bank_balance_after: z.string(),
});

export const AdminWithdrawalRecordSchema = z.object({
  id: dbIdSchema,
  global_id: z.string().regex(/^\d{10}$/),
  amount_efhc: z.string(),
  status: z.string(),
  external_address: z.string().nullable(),
  tx_hash: z.string().nullable(),
  created_at: z.string(),
  processed_at: z.string().nullable(),
  error_message: z.string().nullable(),
  is_vip: z.boolean(),
  payout_pending_confirmation: z.boolean().optional(),
  payout_asset: z.string(),
  tonconnect_transport_kind: z.string().nullable(),
  jetton_master_address: z.string().nullable(),
  jetton_decimals: z.number().nullable(),
  fee_message_ton_amount: z.string().nullable(),
});

export const AdminWithdrawalListResponseSchema = z.array(
  AdminWithdrawalRecordSchema,
);

export const AdminWithdrawApproveRequestSchema = z.object({
  tx_hash: z.string().nullable().optional(),
  payout_ref: z.string().nullable().optional(),
  external_message_boc: z.string().max(10924).nullable().optional(),
  wallet_send_confirmed: z.boolean().optional(),
  wallet_provider: z.string().nullable().optional(),
  sender_wallet_address: z.string().nullable().optional(),
  confirmation_mode: z.enum(["wallet_send", "manual"]).nullable().optional(),
  reason: z.string().max(500).nullable().optional(),
  comment_override: z.string().nullable().optional(),
  comment_auto_translated: z.boolean().optional(),
}).strict();

const payoutRejectionIdentity = {
  payout_ref: z.string().min(1).max(128),
  query_id: z.string().regex(/^[1-9][0-9]{0,19}$/),
  sender_wallet_address: z.string().min(1).max(255),
};
export const AdminWithdrawPayoutRejectionRequestSchema = z.discriminatedUnion("wallet_outcome", [
  z.object({
    ...payoutRejectionIdentity,
    wallet_outcome: z.literal("user_rejected"),
    wallet_rejection_code: z.literal(300),
  }).strict(),
  z.object({
    ...payoutRejectionIdentity,
    wallet_outcome: z.literal("client_not_dispatched"),
  }).strict(),
]);

export const AdminWithdrawPayoutReserveRequestSchema = z.object({
  sender_wallet_address: z.string().nullable().optional(),
  wallet_provider: z.string().nullable().optional(),
}).strict();

export const AdminWithdrawPayoutReservationSchema = z.object({
  ok: z.boolean(),
  status: z.string(),
  reserved: z.boolean(),
  safe_to_send: z.boolean(),
  query_id: z.string().regex(/^\d{1,20}$/).optional(),
  valid_until: z.number().int().positive().optional(),
  recovered: z.boolean(),
  request_id: dbIdSchema,
  idempotency_key: z.string().optional(),
  payout_ref: z.string().optional(),
  external_message_hash: z.string().nullable().optional(),
  tx_hash: z.string().nullable().optional(),
  sender_wallet_address: z.string().optional(),
  wallet_provider: z.string().nullable().optional(),
  recipient_external_address: z.string().optional(),
  amount_efhc: z.string().optional(),
});

export const AdminWithdrawPayoutReservationResponseSchema = z.object({
  ok: z.boolean(),
  result: AdminWithdrawPayoutReservationSchema,
});

export const AdminWithdrawRejectRequestSchema = z.object({
  reason: z.string().min(1).max(500),
  comment_override: z.string().nullable().optional(),
  comment_auto_translated: z.boolean().optional(),
});

export const AdminWithdrawActionResponseSchema = z.object({
  ok: z.boolean(),
  result: z.unknown(),
});

export const AdminWithdrawOutcomeCommentSchema = z.object({
  text: z.string(),
  template_key: z.string().nullable().optional(),
  source: z.string(),
  locale: z.string(),
  manual_override_used: z.boolean().optional(),
  auto_translated: z.boolean().optional(),
});

export const AdminWithdrawOutcomePromoSchema = z.object({
  enabled: z.boolean(),
  key: z.string().nullable().optional(),
  title: z.string().nullable().optional(),
  body: z.string().nullable().optional(),
  cta_label: z.string().nullable().optional(),
  cta_url: z.string().nullable().optional(),
  source: z.string().nullable().optional(),
});

export const AdminWithdrawOutcomeBundleSchema = z.object({
  request_id: dbIdSchema,
  global_id: z.string().regex(/^\d{10}$/),
  outcome_kind: z.string(),
  locale: z.string(),
  comment: AdminWithdrawOutcomeCommentSchema,
  promo: AdminWithdrawOutcomePromoSchema.nullable().optional(),
  top_zone_enabled: z.boolean(),
  metadata: z.record(z.string(), z.unknown()),
});

export const AdminWithdrawOutcomePreviewResponseSchema = z.object({
  request_id: dbIdSchema,
  withdrawal_status: z.string(),
  preview_mode: z.string(),
  bundle: AdminWithdrawOutcomeBundleSchema,
});

export const AdminReferralSummaryItemSchema = z.object({
  inviter_global_id: z.string().regex(/^\d{10}$/),
  active_count: z.number(),
  inactive_count: z.number(),
  total_bonus_efhc: z.string(),
  last_invited_at: z.string().nullable(),
});

export const AdminReferralSummaryResponseSchema = z.object({
  items: z.array(AdminReferralSummaryItemSchema),
  next_cursor: z.string().nullable(),
});

export const AdminReferralLogItemSchema = z.object({
  inviter_global_id: z.string().regex(/^\d{10}$/),
  invitee_global_id: z.string().regex(/^\d{10}$/),
  status: z.enum(["active", "inactive"]),
  invited_at: z.string(),
  activated_at: z.string().nullable(),
  reward_recorded: z.boolean(),
});

export const AdminReferralLogResponseSchema = z.object({
  global_id: z.string().regex(/^\d{10}$/),
  items: z.array(AdminReferralLogItemSchema),
  next_cursor: z.string().nullable(),
});


const economyD8Required = z.string().regex(/^\d+\.\d{8}$/);
const economyD8 = economyD8Required.nullable();
const economySignedD8 = z.string().regex(/^-?\d+\.\d{8}$/).nullable();
const economyD9 = z.string().regex(/^\d+\.\d{9}$/).nullable();
const economyD6 = z.string().regex(/^\d+\.\d{6}$/).nullable();
const economyUtc = z.string().refine(value =>
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/.test(value) &&
  Number.isFinite(Date.parse(value)));
const economyGram = {currency:z.literal("GRAM"), paid:economyD9, legacy_gram_paid_d8:economyD8};
const economyUsdt = {currency:z.literal("USDT"), paid:economyD6, legacy_gram_paid_d8:z.null()};
const economyEfhc = {currency:z.literal("EFHC"), paid:economyD8, legacy_gram_paid_d8:z.null()};

export const AdminEconomyResponseSchema = z.object({
  period: z.enum(["all", "24h", "7d", "30d"]),
  as_of: economyUtc,
  period_start: economyUtc.nullable(),
  history_scope: z.literal("retained_verified"),
  receipts: z.array(z.discriminatedUnion("currency", [
    z.object({...economyGram, efhc_received:economyD8}),
    z.object({...economyUsdt, efhc_received:economyD8}),
    z.object({...economyEfhc, efhc_received:economyD8}),
  ])).length(3),
  receipts_total_efhc_received: economyD8,
  vip_income: z.array(z.discriminatedUnion("currency", [
    z.object(economyGram), z.object(economyUsdt), z.object(economyEfhc),
  ])).length(3),
  withdrawals: z.object({paid_efhc:economyD8Required, pending_held_efhc:economyD8Required}),
  generation: z.object({credited_efhc:economyD8Required, generated_kwh_total:economyD8, pending_kwh:economySignedD8}),
  bonuses: z.object({awarded_efhcb:economyD8Required, outstanding_efhcb:economySignedD8}),
  snapshot: z.object({
    as_of:economyUtc.nullable(), bank_reserve_efhc:economySignedD8,
    users_main_efhc:economySignedD8, users_bonus_efhc:economySignedD8, circulation_efhc:economySignedD8,
  }),
});

export function parseAdminEconomyResponse(value: unknown) {
  const result = AdminEconomyResponseSchema.parse(value);
  const end = Date.parse(result.as_of);
  if (new Set(result.receipts.map(row => row.currency)).size !== 3 ||
      new Set(result.vip_income.map(row => row.currency)).size !== 3 ||
      ((result.period === "all") !== (result.period_start === null)) ||
      (result.period_start !== null && Date.parse(result.period_start) > end) ||
      (result.snapshot.as_of !== null && Date.parse(result.snapshot.as_of) > end) ||
      result.bonuses.outstanding_efhcb !== result.snapshot.users_bonus_efhc) {
    throw new Error("ADMIN_ECONOMY_INVALID_SCOPE");
  }
  return result;
}

export function parseAdminBankBalanceResponse(value: unknown) {
  return AdminBankBalanceResponseSchema.parse(value);
}

export function ensureAdminBankMutationRequest(value: unknown) {
  return AdminBankMutationRequestSchema.parse(value);
}

export function parseAdminBankMutationResponse(value: unknown) {
  return AdminBankMutationResponseSchema.parse(value);
}

export function parseAdminWithdrawalListResponse(value: unknown) {
  return AdminWithdrawalListResponseSchema.parse(value);
}

export function ensureAdminWithdrawApproveRequest(value: unknown) {
  return AdminWithdrawApproveRequestSchema.parse(value);
}

export function ensureAdminWithdrawPayoutRejectionRequest(value: unknown) {
  return AdminWithdrawPayoutRejectionRequestSchema.parse(value);
}

export function ensureAdminWithdrawPayoutReserveRequest(value: unknown) {
  return AdminWithdrawPayoutReserveRequestSchema.parse(value);
}

export function parseAdminWithdrawPayoutReservationResponse(value: unknown) {
  return AdminWithdrawPayoutReservationResponseSchema.parse(value);
}

export function ensureAdminWithdrawRejectRequest(value: unknown) {
  return AdminWithdrawRejectRequestSchema.parse(value);
}

export function parseAdminWithdrawActionResponse(value: unknown) {
  return AdminWithdrawActionResponseSchema.parse(value);
}

export function parseAdminWithdrawOutcomePreviewResponse(
  value: unknown,
) {
  return AdminWithdrawOutcomePreviewResponseSchema.parse(value);
}

export function parseAdminReferralSummaryResponse(value: unknown) {
  return AdminReferralSummaryResponseSchema.parse(value);
}

export function parseAdminReferralLogResponse(value: unknown) {
  return AdminReferralLogResponseSchema.parse(value);
}

