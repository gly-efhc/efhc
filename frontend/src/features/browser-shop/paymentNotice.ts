import type { PaymentIntentStatusResponse } from "../../lib/api/generated/economicUserSeams";

// Presentation only. Checkout eligibility and reservation cleanup use the server lifecycle.
export function paymentNotice(
  intent: PaymentIntentStatusResponse | null,
  nowMs: number,
  signed: boolean,
): string | null {
  if (intent?.purpose !== "shop_external") return null;
  const flow = intent.flow_truth;
  const status = intent.status.toUpperCase();
  if (status === "CONFIRMED" || flow?.product_state === "terminal_success") return null;
  if (flow?.product_state === "manual_review" ||
      ["pending_manual", "parsed_pending_mapping"].includes(flow?.watcher_status ?? "")) {
    return "tasks.status_pending_check";
  }

  const detected = Boolean(intent.external_tx_hash || flow?.watcher_tx_hash);
  if (status === "CANCELED") {
    return !signed && !detected && flow?.lifecycle_terminal && flow.message_key === "payment.flow.canceled"
      ? flow.message_key : null;
  }
  if (flow?.lifecycle_terminal && flow.message_key === "payment.flow.failed") return flow.message_key;

  // Only the server can end confirmation. A reload loses the wallet phase,
  // and no transaction hash yet does not mean the user never sent funds.
  if (status === "EXPIRED" || (flow?.lifecycle_terminal && flow.product_state === "expired")) {
    return "payment.flow.expired";
  }
  if (flow?.message_key === "payment.flow.retrying" && flow.watcher_tx_hash &&
      status === "PENDING" && flow.lifecycle_terminal === false && flow.product_state === "pending_external" &&
      ["error_retry", "error_network_retry"].includes(flow.watcher_status ?? "")) {
    return flow.message_key;
  }
  if (detected) return "payment.flow.network_processing";
  const sendWindowClosed = nowMs >= Date.parse(intent.expires_at);
  return signed || flow?.product_state === "pending_external" || sendWindowClosed
    ? "portal.browser_shop.intent_not_order" : null;
}
