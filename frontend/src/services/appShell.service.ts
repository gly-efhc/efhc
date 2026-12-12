export type HttpsUrl = `${string}://${string}`;

export function buildTonConnectManifestUrl(origin: string): HttpsUrl {
  // GitHub Pages cannot serve /api handlers. The isolated preview supplies its
  // own public manifest; production keeps the existing server-authoritative API.
  const pages = process.env.NEXT_PUBLIC_EFHC_PAGES_PREVIEW === "1";
  const firstSegment = pages && typeof window !== "undefined"
    ? window.location.pathname.split("/").filter(Boolean)[0] || ""
    : "";
  const subpath = pages && firstSegment ? `/${encodeURIComponent(firstSegment)}` : "";
  const url = new URL(pages ? `${subpath}/tonconnect-manifest.json` : "/api/tonconnect-manifest", origin);
  return url.toString() as HttpsUrl;
}

/** A return link must be supplied by the current deployment, never guessed. */
export function resolveTonConnectReturnUrl(value: string | undefined): HttpsUrl | undefined {
  const candidate = value?.trim();
  if (!candidate || /\s/.test(candidate)) return undefined;
  try {
    const url = new URL(candidate);
    if (url.protocol !== "https:" || url.host.toLowerCase() !== "t.me"
      || url.username || url.password || url.hash || !url.pathname.replace(/\//g, "")) return undefined;
    return candidate as HttpsUrl;
  } catch {
    return undefined;
  }
}
