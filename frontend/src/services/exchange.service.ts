import { apiRequest } from "../lib/api";
import { readExchangeD8 } from "../lib/exchangeAmounts";
import { cmp8 } from "../lib/format";
import {
  EXCHANGE_CONVERT_PATH,
  EXCHANGE_PREVIEW_PATH,
  type ExchangeConvertResponse,
  type ExchangePreviewResponse,
} from "../lib/api/generated/economicUserSeams";
import {
  ensureExchangeConvertRequest,
  parseExchangeConvertResponse,
  parseExchangePreviewResponse,
} from "../lib/api/generated/economicUserSeamValidators";

export function normalizeExchangePreview(value: ExchangePreviewResponse): ExchangePreviewResponse | null {
  const available = readExchangeD8(value.available_kwh);
  const max = readExchangeD8(value.max_exchangeable_kwh);
  const rate = readExchangeD8(value.rate_kwh_to_efhc);
  if (!value.ok || available === null || max === null ||
      rate !== "1.00000000" || cmp8(max, available) > 0) return null;
  return { ...value, available_kwh: available, max_exchangeable_kwh: max, rate_kwh_to_efhc: rate };
}

export async function getExchangePreview(): Promise<
  ExchangePreviewResponse
> {
  const raw = await apiRequest<unknown>(
    `${EXCHANGE_PREVIEW_PATH}?fresh=true`,
    "GET",
  );
  const preview = normalizeExchangePreview(parseExchangePreviewResponse(raw));
  if (preview === null) throw new Error("INVALID_EXCHANGE_PREVIEW");
  return preview;
}

export async function convertExchange(args: {
  amountKwh: string;
  idempotencyKey: string;
  beforeSend?: () => boolean;
}): Promise<ExchangeConvertResponse> {
  const body = ensureExchangeConvertRequest({
    amount_kwh: args.amountKwh,
  });
  const raw = await apiRequest<unknown>(EXCHANGE_CONVERT_PATH, "POST", {
    idempotencyKey: args.idempotencyKey,
    beforeSend: args.beforeSend,
    body,
  });
  const receipt = parseExchangeConvertResponse(raw);
  // The operation may already be committed: never turn a display-format issue into a retryable POST failure.
  return {
    ...receipt,
    exchanged_kwh: readExchangeD8(receipt.exchanged_kwh) ?? receipt.exchanged_kwh,
    credited_efhc: readExchangeD8(receipt.credited_efhc) ?? receipt.credited_efhc,
    new_available_kwh: readExchangeD8(receipt.new_available_kwh) ?? receipt.new_available_kwh,
    new__main__balance: readExchangeD8(receipt.new__main__balance) ?? receipt.new__main__balance,
  };
}
