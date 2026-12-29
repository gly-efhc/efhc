import type { Lang } from "../i18n";

export type PortugueseShopLocale = "pt-PT" | "pt-BR";

export function parsePortugueseShopLocale(value: unknown): PortugueseShopLocale | null {
  return value === "pt-PT" || value === "pt-BR" ? value : null;
}

export type ShopEntryLocale = PortugueseShopLocale | Exclude<Lang, "pt">;

const SHOP_ENTRY_LANGS = ["en", "da", "nl", "fil", "fr", "de", "hi", "id", "it", "ja", "ko", "ms", "pl", "ru", "es", "sw", "th", "tr", "uk", "vi"] as const satisfies readonly Exclude<Lang, "pt">[];

export function parseShopEntryLocale(value: unknown): ShopEntryLocale | null {
  return SHOP_ENTRY_LANGS.find(locale => locale === value) ?? parsePortugueseShopLocale(value);
}

/** Presentation-only opt-in for the existing canonical signed Shop link. */
export function appendShopPresentationLocale(input: string, candidate: ShopEntryLocale | null): string {
  const locale = parseShopEntryLocale(candidate);
  if (!locale) return input;
  try {
    const destination = new URL(input);
    if (destination.protocol !== "https:" || destination.username || destination.password
      || !/^(?:\/efhc)?\/(?:shop|browser-shop)\/?$/.test(destination.pathname)
      || destination.searchParams.has("shopLocale")) return input;
    // Keep the existing path, query bytes and any checkout credential in the original fragment.
    const hashIndex = input.indexOf("#");
    const beforeHash = hashIndex < 0 ? input : input.slice(0, hashIndex);
    const hash = hashIndex < 0 ? "" : input.slice(hashIndex);
    const separator = beforeHash.endsWith("?") || beforeHash.endsWith("&")
      ? "" : beforeHash.includes("?") ? "&" : "?";
    return `${beforeHash}${separator}shopLocale=${locale}${hash}`;
  } catch {
    return input;
  }
}
