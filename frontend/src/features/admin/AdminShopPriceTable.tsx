import React, { useEffect, useRef, useState } from "react";
import { Button } from "../../components/ui/Button";

export type PriceField = "price_ton" | "price_usdt" | "price_efhc" | "reference_price_ton" | "reference_price_usdt" | "reference_price_efhc";

export type ShopPriceRow = {
  sku: string;
  code?: string;
  id?: string | number | null;
  is_active?: boolean;
  active?: boolean;
  status?: string;
  price_ton?: string | null;
  price_usdt?: string | null;
  price_efhc?: string | null;
  reference_price_ton?: string | null;
  reference_price_usdt?: string | null;
  reference_price_efhc?: string | null;
  discount_percent_ton?: number | null;
  discount_percent_usdt?: number | null;
  discount_percent_efhc?: number | null;
  methods?: Record<string, { price?: string }> | null;
};

const fixedAmounts = ["10", "50", "100", "150", "200", "250", "300", "350", "500", "750", "1000", "1500", "2000", "2500", "3000"] as const;
const customCode = "EFHC_PACKAGE_CUSTOM";
const vipCode = "EFHC_VIP_NFT_ANY";
const selectedCode = vipCode + "_SELECTED_PRICE";

function itemCode(row: ShopPriceRow): string {
  return String(row.code || row.sku).trim().toUpperCase();
}
function isActive(row: ShopPriceRow | undefined): boolean {
  return Boolean(row?.id != null && (row.is_active ?? row.active ?? (row.status === "live")) && row.status !== "hidden" && row.status !== "draft");
}
function readPrice(row: ShopPriceRow | undefined, field: PriceField): string {
  if (!row) return "";
  const direct = row[field];
  if (direct != null && direct !== "") return String(direct);
  if (field.startsWith("reference_")) return "";
  const method = field === "price_efhc" ? "EFHC" : field === "price_ton" ? "TON" : "USDT";
  return row.methods?.[method]?.price || "";
}
function decimals(field: PriceField): number {
  return field.endsWith("_efhc") ? 8 : 2;
}
function decimalInput(value: string, precision: number): boolean {
  return new RegExp("^\\d+(?:\\.\\d{0," + precision + "})?$").test(value);
}
function scaled(value: string, precision: number): bigint | null {
  if (!decimalInput(value, precision)) return null;
  const [whole, fraction = ""] = value.split(".");
  try { return BigInt(whole) * (10n ** BigInt(precision)) + BigInt(fraction.padEnd(precision, "0") || "0"); }
  catch { return null; }
}
function calculated(rate: string, nominal: string): string {
  const raw = scaled(rate, 2);
  if (raw == null || raw <= 0n) return "";
  const amount = raw * BigInt(nominal);
  return (amount / 100n).toString() + "." + (amount % 100n).toString().padStart(2, "0");
}

function priceEditorChanged(value: string, original: string, precision: number): boolean {
  const next = scaled(value, precision);
  const previous = scaled(original, precision);
  return next === null || previous === null ? value !== original : next !== previous;
}

type DiscountCurrency = "GRAM" | "USDT" | "EFHC";
type Editing = { code: string; field: PriceField; value: string; original: string; label: string; currency?: DiscountCurrency };
function discountValue(row: ShopPriceRow | undefined, currency: DiscountCurrency, actual: string, reference: string): string {
  const stored = currency === "GRAM" ? row?.discount_percent_ton : currency === "USDT"
    ? row?.discount_percent_usdt : row?.discount_percent_efhc;
  if (typeof stored === "number" && Number.isInteger(stored) && stored >= 0 && stored <= 20) return String(stored);
  const precision = currency === "EFHC" ? 8 : 2;
  const a = scaled(actual, precision), r = scaled(reference, precision);
  if (a == null || a <= 0n || r == null || r <= a) return "0";
  const percent = (r - a) * 100n / r;
  return String(percent > 20n ? 20n : percent);
}
function validDiscount(value: string): boolean {
  return /^\d{1,2}$/.test(value) && Number(value) <= 20;
}
type Props = {
  rows: ShopPriceRow[];
  busy: boolean;
  onPrice: (code: string, field: PriceField, value: string) => Promise<boolean>;
  onActivity: (code: string | null, active: boolean) => Promise<boolean>;
  onDiscount: (code: string, currency: DiscountCurrency, percent: number) => Promise<boolean>;
};

export function AdminShopPriceTable({ rows, busy, onPrice, onActivity, onDiscount }: Props) {
  const [edit, setEdit] = useState<Editing | null>(null);
  const [currency, setCurrency] = useState<"GRAM" | "USDT" | "EFHC">("GRAM");
  const priceField: PriceField = currency === "GRAM" ? "price_ton" : currency === "USDT" ? "price_usdt" : "price_efhc";
  const referenceField: PriceField = currency === "GRAM" ? "reference_price_ton" : currency === "USDT" ? "reference_price_usdt" : "reference_price_efhc";
  const inputRef = useRef<HTMLInputElement | null>(null);
  const editorRef = useRef<HTMLFormElement | null>(null);
  const allRef = useRef<HTMLInputElement | null>(null);
  const [pending, setPending] = useState(false);
  const pendingRef = useRef(false);
  const byCode = new Map(rows.map(row => [itemCode(row), row]));
  const legacyVip = byCode.get("EFHC_VIP_NFT");
  const legacyTier = byCode.get("EFHC_VIP_NFT_SELECTED_PRICE");
  if (!byCode.has(vipCode) && legacyVip) byCode.set(vipCode, legacyVip);
  if (!byCode.has(selectedCode) && legacyTier) byCode.set(selectedCode, legacyTier);
  const fixedCodes = fixedAmounts.map(amount => "EFHC_PACKAGE_" + amount);
  const canonicalCodes = [...fixedCodes, customCode, vipCode];
  const complete = canonicalCodes.every(code => byCode.get(code)?.id != null);
  const activeCount = canonicalCodes.filter(code => isActive(byCode.get(code))).length;
  const allActive = complete && activeCount === canonicalCodes.length;
  const disabled = busy || pending;
  useEffect(() => { if (allRef.current) allRef.current.indeterminate = activeCount > 0 && activeCount < canonicalCodes.length; }, [activeCount, canonicalCodes.length]);
  useEffect(() => { if (edit) inputRef.current?.focus(); }, [edit?.code, edit?.field]);
  useEffect(() => {
    if (!edit) return;
    const dismissOutside = (event: PointerEvent) => {
      if (!pendingRef.current && event.target instanceof Node && editorRef.current
        && !editorRef.current.contains(event.target)) setEdit(null);
    };
    document.addEventListener("pointerdown", dismissOutside, true);
    return () => document.removeEventListener("pointerdown", dismissOutside, true);
  }, [edit?.code, edit?.field]);
  async function submit() {
    if (!edit || disabled || pendingRef.current) return;
    const precision = edit.currency ? 0 : decimals(edit.field);
    if (!priceEditorChanged(edit.value, edit.original, precision)) return;
    if (edit.currency ? !validDiscount(edit.value) : (!decimalInput(edit.value, precision) || edit.value.endsWith("."))) return;
    pendingRef.current = true;
    setPending(true);
    try {
      const saved = edit.currency ? await onDiscount(edit.code, edit.currency, Number(edit.value))
        : await onPrice(edit.code, edit.field, edit.value);
      if (saved) setEdit(null);
    } finally { pendingRef.current = false; setPending(false); }
  }
  async function toggle(code: string | null, active: boolean) {
    if (disabled || pendingRef.current) return;
    pendingRef.current = true;
    setPending(true);
    try { await onActivity(code, active); }
    finally { pendingRef.current = false; setPending(false); }
  }
  function activeCell(code: string, label: string) {
    const row = byCode.get(code);
    return <input type="checkbox" checked={isActive(row)} disabled={disabled || row?.id == null} aria-label={label + " — активен"} onChange={event => void toggle(code, event.target.checked)} />;
  }
  function priceCell(code: string, field: PriceField, label: string, reference?: string, discountCurrency?: DiscountCurrency) {
    const row = byCode.get(code);
    const raw = readPrice(row, field);
    const precision = decimals(field);
    const exact = scaled(raw, precision);
    const unit = 10n ** BigInt(precision);
    const value = exact == null ? raw : `${exact / unit}.${(exact % unit).toString().padStart(precision, "0")}`;
    const showReference = Boolean(reference) && scaled(reference || "", precision) !== exact;
    const selected = edit?.code === code && edit.field === field;
    const discount = discountCurrency ? discountValue(row, discountCurrency, value, reference || "") : null;
    const changed = selected && priceEditorChanged(edit.value, edit.original, edit.currency ? 0 : precision);
    const valid = !selected || (edit.currency ? validDiscount(edit.value) : decimalInput(edit.value, precision) && !edit.value.endsWith("."));
    return <div className="min-w-0">
      {selected ? <form ref={editorRef} className="flex min-w-0 items-center gap-1" data-admin-shop-price-inline="true"
        onSubmit={event => { event.preventDefault(); if (changed) void submit(); }}>
        <input ref={inputRef} className="efhc-input !px-1 !py-1 min-w-0 flex-1 text-right" aria-label={label} inputMode={edit.currency ? "numeric" : "decimal"} value={edit.value}
          onChange={event => {
            const draft = event.target.value.replace(",", ".");
            if (edit.currency) {
              if (/^\d{0,2}$/.test(draft)) setEdit(current => current ? {...current, value: draft !== "" && Number(draft) > 20 ? "20" : draft} : null);
            } else if (draft === "" || decimalInput(draft, precision)) setEdit(current => current ? {...current, value: draft} : null);
          }} onKeyDown={event => { if (event.key === "Escape" && !disabled) setEdit(null); }} disabled={disabled} />
        {edit.currency ? <span className="shrink-0">%</span> : null}
        <button type={changed ? "submit" : "button"} className="efhc-admin-shop-price-action shrink-0"
          aria-label={changed ? (edit.currency ? "Сохранить скидку" : "Сохранить цену") : "Отмена"}
          disabled={disabled || (changed && !valid)}
          onClick={changed ? undefined : () => setEdit(null)}>
          {changed ? <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m5 12 4 4L19 6" /></svg>
            : <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg>}
        </button>
      </form> : <button type="button" className="block w-full min-w-0 rounded-md px-1 py-2 text-right tabular-nums whitespace-nowrap" disabled={disabled || (row?.id == null && !(code === selectedCode && byCode.get(vipCode)?.id != null))} aria-label={label} onClick={() => {
        const draft = discount === null ? value : discount;
        setEdit({code, field, value: draft, original: draft, label, currency: discountCurrency});
      }}>
        {showReference && reference ? <small className="block text-[color:var(--tg-hint)] tabular-nums" style={reference.length > 13 ? { fontSize: "clamp(0.55rem, 2.3vw, 0.75rem)" } : undefined} title="Цена по общему курсу">{reference}</small> : null}
        <span className="font-semibold" style={value.length > 13 ? { fontSize: "clamp(0.6rem, 2.5vw, 0.875rem)" } : undefined}>{value || "—"}</span>
        {discount !== null ? <small className="ml-2 text-[color:var(--tg-hint)] tabular-nums" title="Скидка">{discount}%</small> : null}
      </button>}
    </div>;
  }
  const custom = byCode.get(customCode);
  return <div className="w-full min-w-0 space-y-3" data-admin-shop-price-table="canonical">
    <div className="grid grid-cols-3 gap-2" data-admin-shop-currency-switch="true" role="group" aria-label="Валюта цены">
      {(["GRAM", "USDT", "EFHC"] as const).map(value => <Button key={value} variant={currency === value ? "primary" : "secondary"} aria-pressed={currency === value} disabled={disabled} onClick={() => { setEdit(null); setCurrency(value); }} className="min-w-0 !px-2">{value}</Button>)}
    </div>
    <table className="w-full border-collapse text-sm table-fixed" aria-label="Цены товаров Магазина">
      <thead><tr className="border-b border-[color:var(--tg-hint)]/25">
        <th scope="col" className="w-8 text-center"><input ref={allRef} type="checkbox" checked={allActive} disabled={disabled || !complete} aria-label="Все товары активны" title="Все 17 товаров" onChange={event => void toggle(null, event.target.checked)} /></th>
        <th scope="col" className="px-2 text-left">Товар</th>
        <th scope="col" className="w-[46%] px-2 text-right">{currency}</th>
      </tr></thead>
      <tbody>
        {currency !== "EFHC" ? <>
          <tr className="border-b border-[color:var(--tg-hint)]/25">
            <td className="text-center">{activeCell(customCode, "Свободный выбор")}</td><th scope="row" className="px-2 text-left font-medium">Курс / 1 EFHCm</th>
            <td>{priceCell(customCode, priceField, "Курс " + currency + " за 1 EFHCm")}</td>
          </tr>
          {fixedAmounts.map(amount => {
            const code = "EFHC_PACKAGE_" + amount;
            return <tr key={code} className="border-b border-[color:var(--tg-hint)]/15" data-admin-shop-fixed-product={code}>
              <td className="text-center">{activeCell(code, amount + " EFHCm")}</td><th scope="row" className="px-2 font-medium text-left">{amount} EFHCm</th>
              <td>{priceCell(code, priceField, amount + " EFHCm, скидка " + currency, calculated(readPrice(custom, priceField), amount), currency)}</td>
            </tr>;
          })}
        </> : null}
        <tr className="border-b border-[color:var(--tg-hint)]/25">
          <td className="text-center" rowSpan={2}>{activeCell(vipCode,"EFHC VIP NFT")}</td>
          <th scope="row" className="px-2 text-left font-medium">VIP NFT<br/><small>Рыночная</small></th>
          <td>{priceCell(vipCode, referenceField, "VIP NFT, рыночная " + currency)}</td>
        </tr>
        <tr className="border-b border-[color:var(--tg-hint)]/15"><th scope="row" className="px-2 text-left font-medium">Акционная</th><td>{priceCell(vipCode, priceField, "VIP NFT, скидка " + currency, readPrice(byCode.get(vipCode), referenceField), currency)}</td></tr>
        {currency === "EFHC" ? <tr><td/><th scope="row" className="px-2 text-left font-medium">Выбор номера</th><td>{priceCell(selectedCode,"price_efhc","Цена выбора номера EFHC")}</td></tr> : null}
      </tbody>
    </table>
  </div>;
}
