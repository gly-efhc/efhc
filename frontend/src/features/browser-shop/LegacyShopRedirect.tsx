import { useEffect } from "react";
import { useRouter } from "next/router";
import { legacyShopRedirectPath, type CanonicalShopPath } from "../../lib/portal/shopPath";

/** Temporary transition for previously issued links and old PWA documents.
 * No Shop query, credential exchange or financial operation runs here. */
export default function LegacyShopRedirect({ destination }: { destination: CanonicalShopPath }) {
  const { basePath } = useRouter();
  useEffect(() => {
    window.location.replace(legacyShopRedirectPath(destination, basePath, window.location.search, window.location.hash));
  }, [basePath, destination]);
  return null;
}
