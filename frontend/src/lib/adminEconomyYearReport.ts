import { z } from "zod";

const d8 = z.string().regex(/^\d+\.\d{8}$/).nullable();
const signedD8 = z.string().regex(/^-?\d+\.\d{8}$/).nullable();
const d9 = z.string().regex(/^\d+\.\d{9}$/).nullable();
const d6 = z.string().regex(/^\d+\.\d{6}$/).nullable();
const utcDate = z.string().refine(value =>
  /^\d{4}-\d{2}-\d{2}$/.test(value) && Number.isFinite(Date.parse(value)) &&
  new Date(value+"T00:00:00Z").toISOString().slice(0,10) === value);
const monthDate = utcDate.refine(value => value.endsWith("-01"));
const utcTime = z.string().refine(value =>
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/.test(value) &&
  Number.isFinite(Date.parse(value)));
const coverage = z.enum(["retained_verified", "expired_possible"]);
const values = z.object({
  gram_paid: d9, gram_legacy_paid: d8, usdt_paid: d6, efhc_paid: d8,
  gram_received: d8, usdt_received: d8, efhc_received: d8, receipts_total: d8,
  vip_gram_paid: d9, vip_gram_legacy_paid: d8, vip_usdt_paid: d6, vip_efhc_paid: d8,
  withdrawals_paid: d8, generation_credited: d8, bonus_awarded: d8,
  stock_reserve: signedD8, stock_users_main: signedD8, stock_users_bonus: signedD8,
  stock_circulation: signedD8, stock_generated_kwh: d8, stock_pending_kwh: signedD8,
  stock_pending_held: d8,
  stock_actual_mass: signedD8, stock_panel_spent: d8, stock_converted_kwh: d8,
  stock_new_obligations: signedD8, stock_fixed_obligations: signedD8,
  stock_integrity_delta: signedD8,
  bank_opening: signedD8, bank_credit: d8, bank_debit: d8, bank_closing: signedD8,
}).strict();
export type EconomyPeriodMetricValues = z.infer<typeof values>;
const flowKeys = [
  "gram_paid", "gram_legacy_paid", "usdt_paid", "efhc_paid",
  "gram_received", "usdt_received", "efhc_received", "receipts_total",
  "vip_gram_paid", "vip_gram_legacy_paid", "vip_usdt_paid", "vip_efhc_paid",
  "withdrawals_paid", "generation_credited", "bonus_awarded",
] as const;
const stockKeys = [
  "stock_reserve", "stock_users_main", "stock_users_bonus", "stock_circulation",
  "stock_generated_kwh", "stock_pending_kwh", "stock_pending_held",
  "stock_actual_mass", "stock_panel_spent", "stock_converted_kwh",
  "stock_new_obligations", "stock_fixed_obligations", "stock_integrity_delta",
] as const;

const periodSlice = z.object({
  month_start: monthDate, period_end: utcDate, computed_at: utcTime,
  state: z.enum(["closed", "partial"]), coverage, values,
  stock_as_of: utcTime.nullable(), pending_as_of: utcTime.nullable(),
}).strict();
const annual = z.object({
  year: z.number().int().min(2026).max(2029),
  period_start: monthDate, period_end: utcDate,
  expected_months: z.number().int().min(0).max(12),
  periods: z.array(periodSlice).max(12),
  missing_months: z.array(monthDate).max(12),
  coverage, values,
  stock_as_of: utcTime.nullable(), pending_as_of: utcTime.nullable(),
  partial_fields: z.array(z.enum([...flowKeys, "bank_credit", "bank_debit"])).max(flowKeys.length+2),
}).strict();
const response = z.object({
  months: z.array(z.never()).length(0), next_before: z.null(),
  year_report: annual,
}).strict();
export type EconomyYearReport = z.infer<typeof annual>;
export type AdminEconomyYearResponse = z.infer<typeof response>;

function invalid(): never { throw new Error("ADMIN_ECONOMY_YEAR_INVALID_SCOPE"); }

export function parseAdminEconomyYearResponse(input: unknown, expectedYear: string): AdminEconomyYearResponse {
  const result = response.parse(input), report = result.year_report;
  if (String(report.year) !== expectedYear || report.period_start !== expectedYear+"-01-01") invalid();
  const yearEnd = String(report.year+1)+"-01-01";
  if (report.period_end < report.period_start || report.period_end > yearEnd) invalid();
  const starts = Array.from({length:12}, (_,index)=>`${report.year}-${String(index+1).padStart(2,"0")}-01`)
    .filter(start=>start <= report.period_end);
  if (starts.length !== report.expected_months) invalid();
  const accounted = new Set<string>();
  let previous = "";
  for (const item of report.periods) {
    const end = new Date(item.month_start+"T00:00:00Z");
    end.setUTCMonth(end.getUTCMonth()+1);
    const next = end.toISOString().slice(0,10);
    const boundary = next < report.period_end ? next : report.period_end;
    if (!starts.includes(item.month_start) || item.month_start <= previous ||
        item.period_end !== boundary || Date.parse(item.computed_at) < Date.parse(boundary+"T00:00:00Z") ||
        (item.state === "closed") !== (boundary === next) ||
        (item.stock_as_of === null && stockKeys.some(key=>item.values[key] !== null)) ||
        (item.stock_as_of !== null && Date.parse(item.stock_as_of) < Date.parse(item.month_start+"T00:00:00Z")) ||
        (item.pending_as_of === null && item.values.stock_pending_held !== null)) invalid();
    previous = item.month_start;
    accounted.add(item.month_start);
  }
  for (const start of report.missing_months) {
    if (!starts.includes(start) || accounted.has(start)) invalid();
    accounted.add(start);
  }
  if (accounted.size !== starts.length) invalid();
  const incomplete = report.missing_months.length > 0 ||
    report.periods.some(item=>item.coverage !== "retained_verified");
  if ((report.coverage === "expired_possible") !== incomplete) invalid();
  const partial = new Set(report.partial_fields);
  if (partial.size !== report.partial_fields.length) invalid();
  for (const key of flowKeys) {
    const known = report.periods.filter(item=>item.values[key] !== null).length;
    const completed = starts.filter(start=>start < report.period_end).length;
    if ((known === 0) !== (report.values[key] === null) ||
        partial.has(key) !== (incomplete || known !== completed)) invalid();
  }
  const latest = report.periods.filter(item=>item.stock_as_of !== null)
    .sort((a,b)=>Date.parse(b.stock_as_of!) - Date.parse(a.stock_as_of!))[0];
  if (report.stock_as_of !== (latest?.stock_as_of ?? null) ||
      report.pending_as_of !== (latest?.pending_as_of ?? null) ||
      stockKeys.some(key=>report.values[key] !== (latest?.values[key] ?? null))) invalid();
  return result;
}
