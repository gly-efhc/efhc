import React, { useEffect, useRef, useState } from "react";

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

type Editing = { code: string; field: PriceField; value: string; label: string };
type Props = {
  rows: ShopPriceRow[];
  busy: boolean;
  onPrice: (code: string, field: PriceField, value: string) => Promise<boolean>;
  onActivity: (code: string | null, active: boolean) => Promise<boolean>;
};

export function AdminShopPriceTable({ rows, busy, onPrice, onActivity }: Props) {
  const [edit, setEdit] = useState<Editing | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const allRef = useRef<HTMLInputElement | null>(null);
  const [pending, setPending] = useState(false);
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
  async function submit() {
    if (!edit || disabled || !decimalInput(edit.value, decimals(edit.field)) || edit.value.endsWith(".")) return;
    setPending(true);
    try { if (await onPrice(edit.code, edit.field, edit.value)) setEdit(null); }
    finally { setPending(false); }
  }
  async function toggle(code: string | null, active: boolean) {
    if (disabled) return;
    setPending(true);
    try { await onActivity(code, active); }
    finally { setPending(false); }
  }
  function activeCell(code: string, label: string) {
    const row = byCode.get(code);
    return <input type="checkbox" checked={isActive(row)} disabled={disabled || row?.id == null} aria-label={label + " — активен"} onChange={event => void toggle(code, event.target.checked)} />;
  }
  function priceCell(code: string, field: PriceField, label: string, reference?: string) {
    const row = byCode.get(code);
    const value = readPrice(row, field);
    const selected = edit?.code === code && edit.field === field;
    return <div className="min-w-0">
      {selected ? <div className="flex min-w-0 flex-col gap-1">
        <input ref={inputRef} className="efhc-input !px-1 !py-1 min-w-0 text-right" aria-label={label} inputMode="decimal" value={edit.value} onChange={event => { const draft = event.target.value.replace(",", "."); if (draft === "" || decimalInput(draft, decimals(field))) setEdit(current => current ? {...current, value: draft} : null); }} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); void submit(); } else if (event.key === "Escape" && !disabled) setEdit(null); }} disabled={disabled} />
        <div className="flex justify-end gap-2">
          <button type="button" className="efhc-admin-control-label px-2" aria-label="Сохранить цену" disabled={disabled || !decimalInput(edit.value, decimals(field)) || edit.value.endsWith(".")} onClick={() => void submit()}>✓</button>
          <button type="button" className="efhc-admin-control-label px-2" aria-label="Отмена" disabled={disabled} onClick={() => setEdit(null)}>×</button>
        </div>
      </div> : <button type="button" className="block w-full min-w-0 rounded-md px-1 py-2 text-right tabular-nums whitespace-nowrap" disabled={disabled || (row?.id == null && !(code === selectedCode && byCode.get(vipCode)?.id != null))} aria-label={label} onClick={() => setEdit({code, field, value, label})}>
        {reference ? <small className="block text-[color:var(--tg-hint)] tabular-nums" title="Цена по общему курсу">{reference}</small> : null}
        <span className="font-semibold">{value || "—"}</span>
      </button>}
    </div>;
  }
  const custom = byCode.get(customCode);
  return <div className="w-full overflow-x-auto" data-admin-shop-price-table="canonical">
    <table className="w-full border-collapse text-sm" aria-label="Цены товаров Магазина">
      <thead><tr className="border-b border-[color:var(--tg-hint)]/25">
        <th scope="col" className="w-8 text-center"><input ref={allRef} type="checkbox" checked={allActive} disabled={disabled || !complete} aria-label="Все товары активны" onChange={event => void toggle(null, event.target.checked)} /></th>
        <th scope="col" className="px-1 text-left">Товар</th>
        <th scope="col" className="px-1 text-right">GRAM</th>
        <th scope="col" className="px-1 text-right">USDT</th>
      </tr></thead>
      <tbody>
        <tr className="border-b border-[color:var(--tg-hint)]/25">
          <td className="text-center">{activeCell(customCode, "Свободный выбор")}</td><th scope="row" className="px-1 text-left font-medium">Курс / 1 EFHCm</th>
          <td>{priceCell(customCode,"price_ton","Курс GRAM за 1 EFHCm")}</td>
          <td>{priceCell(customCode,"price_usdt","Курс USDT за 1 EFHCm")}</td>
        </tr>
        {fixedAmounts.map(amount => {
          const code = "EFHC_PACKAGE_" + amount;
          return <tr key={code} className="border-b border-[color:var(--tg-hint)]/15" data-admin-shop-fixed-product={code}>
            <td className="text-center">{activeCell(code, amount + " EFHCm")}</td><th scope="row" className="px-1 font-medium text-left whitespace-nowrap">{amount} EFHCm</th>
            <td>{priceCell(code,"price_ton",amount + " EFHCm, цена GRAM",calculated(readPrice(custom,"price_ton"),amount))}</td>
            <td>{priceCell(code,"price_usdt",amount + " EFHCm, цена USDT",calculated(readPrice(custom,"price_usdt"),amount))}</td>
          </tr>;
        })}
        <tr className="border-t border-[color:var(--tg-hint)]/40"><td className="text-center" rowSpan={3}>{activeCell(vipCode,"EFHC VIP NFT")}</td><th scope="row" className="px-1 text-left">VIP NFT<br/><small>Базовая</small></th><td>{priceCell(vipCode,"reference_price_ton","VIP NFT, базовая GRAM")}</td><td>{priceCell(vipCode,"reference_price_usdt","VIP NFT, базовая USDT")}</td></tr>
        <tr className="border-b border-[color:var(--tg-hint)]/15"><th className="px-1 text-left font-medium">Акционная</th><td>{priceCell(vipCode,"price_ton","VIP NFT, акционная GRAM")}</td><td>{priceCell(vipCode,"price_usdt","VIP NFT, акционная USDT")}</td></tr>
        <tr className="border-b border-[color:var(--tg-hint)]/15"><th className="px-1 text-left font-medium">EFHC</th><td>{priceCell(vipCode,"reference_price_efhc","VIP NFT, базовая EFHC")}</td><td>{priceCell(vipCode,"price_efhc","VIP NFT, акционная EFHC")}</td></tr>
        <tr><td/><th scope="row" className="px-1 text-left font-medium">Выбор номера · EFHC</th><td colSpan={2}>{priceCell(selectedCode,"price_efhc","Цена выбора номера EFHC")}</td></tr>
      </tbody>
    </table>
  </div>;
}
