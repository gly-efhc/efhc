export type PortugueseShopLocale = "pt-PT" | "pt-BR";

export function parsePortugueseShopLocale(value: unknown): PortugueseShopLocale | null {
  return value === "pt-PT" || value === "pt-BR" ? value : null;
}

/** Presentation-only opt-in for the existing canonical signed Shop link. */
export function appendShopPresentationLocale(input: string, candidate: PortugueseShopLocale | null): string {
  const locale = parsePortugueseShopLocale(candidate);
  if (!locale) return input;
  try {
    const destination = new URL(input);
    if (destination.protocol !== "https:" || destination.username || destination.password
      || !/^(?:\/efhc)?\/browser-shop\/?$/.test(destination.pathname)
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
