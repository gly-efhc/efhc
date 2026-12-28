import { beginCell, Cell, loadMessage, storeMessage } from "@ton/core";
import type { WalletTransactionResult } from "./types";

/** TEP-467 external-message lookup identity is diagnostic only. It is not
 * a transaction hash, an on-chain receipt, or permission to credit/pay. */
type WalletReceipt = { messageHash: string | null; traceId: string | null };
let owner: string | null = null;
const receipts = new Map<string, WalletReceipt>();

export function recordTonConnectReceipt(globalId: string, operation: "deposit" | "shop" | "payout", result: WalletTransactionResult) {
  if (!/^\d{10}$/.test(globalId) || result.provider !== "tonconnect" || !result.boc) return;
  if (owner !== globalId) { receipts.clear(); owner = globalId; }
  let messageHash: string | null = null;
  try {
    const message = loadMessage(Cell.fromBase64(result.boc).beginParse());
    if (message.info.type === "external-in") {
      const normalized = { ...message, init: null, info: { ...message.info, src: undefined, importFee: 0n } };
      messageHash = beginCell().store(storeMessage(normalized, { forceRef: true })).endCell().hash().toString("hex");
    }
  } catch { /* Lookup metadata must never interrupt an official wallet success. */ }
  receipts.set(operation, { messageHash, traceId: result.traceId });
}

export function readTonConnectReceipt(globalId: string, operation: "deposit" | "shop" | "payout"): WalletReceipt | null {
  return owner === globalId ? receipts.get(operation) ?? null : null;
}
