/** Display only server-provided measurements; missing is not zero. */
export function adsCount(value: unknown): string {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0
    ? String(value) : "—";
}
export function adsMoney(value: unknown): string {
  return typeof value === "string" && /^-?\d+(?:\.\d+)?$/.test(value)
    ? "$" + value : "—";
}
export function adsRate(value: unknown, denominator: unknown): string {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0 ||
      typeof denominator !== "number" || !Number.isSafeInteger(denominator) || denominator <= 0) return "—";
  const percent = value * 100;
  return Number.isFinite(percent) ? percent.toFixed(1) + "%" : "—";
}
