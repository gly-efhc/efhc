export type CanonicalShopPath = "/shop" | "/shop/profile" | "/shop/orders";

/** Fixed route migration only. Preserve opaque handoff bytes, never derive a destination from user input. */
export function legacyShopRedirectPath(destination: CanonicalShopPath, basePath: string, search: string, hash: string): string {
  if (!["/shop", "/shop/profile", "/shop/orders"].includes(destination) || (basePath && (!basePath.startsWith("/") || basePath.startsWith("//") || /[?#\\]/.test(basePath)))) {
    throw new Error("SHOP_REDIRECT_PATH_INVALID");
  }
  return `${basePath}${destination}/${search}${hash}`;
}
