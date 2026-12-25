import type { ReactNode } from "react";

// Presentation only: the caller supplies the existing, already formatted
// amount. Preserve every sign, digit, separator, grouping space and suffix.
const DISPLAY_DECIMAL = /^((?:[+−-]?\$?|\$[+−-])\d+(?:[ \u00a0\u202f]\d{3})*)([.,]\d+)?([ \u00a0\u202f]*(?:EFHCm|EFHCb|EFHCj|EFHC|GRAM|TON|USDT|USD|kWh(?:\/[сs])?|%|\$))?$/;

export function splitAdminDecimalText(value: string): { whole: string; fraction: string; suffix: string } | null {
  const match = DISPLAY_DECIMAL.exec(value);
  if (!match) return null;
  return { whole: match[1], fraction: match[2] || "", suffix: match[3] || "" };
}

export function AdminDecimalText({ value }: { value: string }) {
  const parts = splitAdminDecimalText(value);
  if (!parts) return <>{value}</>;
  return <span data-admin-decimal-text="true"><span data-admin-decimal-part="whole">{parts.whole}</span>{parts.fraction ? <span data-admin-decimal-part="fraction">{parts.fraction}</span> : null}{parts.suffix}</span>;
}

export function renderAdminDecimal(value: ReactNode, enabled: boolean | undefined): ReactNode {
  return enabled && (typeof value === "string" || (typeof value === "number" && Number.isFinite(value)))
    ? <AdminDecimalText value={String(value)} /> : value;
}
