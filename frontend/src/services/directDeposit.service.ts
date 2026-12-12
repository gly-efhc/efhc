import { z } from "zod";

import { apiRequest } from "../lib/api";

const directDepositOpenSchema = z.object({
  purpose: z.literal("direct_efhc_jetton_deposit"),
  asset: z.literal("EFHC"),
  receiver_owner_address: z.string().min(1),
  jetton_master_address: z.string().min(1),
  jetton_decimals: z.literal(8),
  forward_payload_text: z.string().regex(/^EFHC:GID:\d{10}$/),
  fee_message_ton_amount: z.string().min(1),
  forward_ton_amount: z.string().min(1),
  memo_binding: z.literal("global_id"),
});

export type DirectDepositOpen = z.infer<typeof directDepositOpenSchema>;

export async function openDirectDeposit(): Promise<DirectDepositOpen> {
  const raw = await apiRequest<unknown>("/deposit/direct-open", "GET");
  return directDepositOpenSchema.parse(raw);
}

const sharedDepositCheckSchema = z.object({
  ok: z.literal(true),
  state: z.enum(["checked", "busy", "cooldown"]),
});

/** The server verifies the global treasury inbox, never a client-supplied tx. */
export async function notifyDirectDepositSubmitted() {
  // Global financial POST policy requires an Idempotency-Key even though this
  // endpoint only schedules verification; credits remain keyed by on-chain tx.
  const result = await apiRequest<unknown>("/deposit/direct-check", "POST", {
    idempotencyKey: crypto.randomUUID(),
    body: { submitted: true },
  });
  return sharedDepositCheckSchema.parse(result);
}
