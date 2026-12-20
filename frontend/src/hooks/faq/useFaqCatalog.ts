import { publicAssetPath } from "../../lib/publicAssetPath";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { usePortugueseLocale } from "../usePortugueseLocale";

import type { FaqCatalog } from "../../data/faq/types";
import { toFaqCatalog } from "../../data/faq/catalogs";
import type { Lang } from "../../lib/i18n";
import { emitRuntimeProgress } from "../../lib/runtimeProgress";
import { queryKeys } from "../../queries/queryKeys";
import initialCatalog from "../../../public/faq/en.json";

type FaqAssetLocale = Lang | "pt-BR";

const initialCatalogView = toFaqCatalog(initialCatalog, "en");

async function readCatalog(
  response: Response,
  lang: FaqAssetLocale,
  onProgress: (value: number) => void,
): Promise<FaqCatalog> {
  if (!response.ok) {
    throw new Error(`FAQ_HTTP_${response.status}`);
  }
  const total = Number(response.headers.get("content-length") || 0);
  if (!response.body || !total) {
    onProgress(90);
    return toFaqCatalog(await response.json(), lang);
  }
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let received = 0;
  while (true) {
    const result = await reader.read();
    if (result.done) break;
    chunks.push(result.value);
    received += result.value.byteLength;
    onProgress(
      Math.min(90, Math.round((received / total) * 90)),
    );
  }
  const bytes = new Uint8Array(received);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return toFaqCatalog(JSON.parse(new TextDecoder().decode(bytes)), lang);
}

export function useFaqCatalog(lang: Lang) {
  const portugueseLocale = usePortugueseLocale();
  // Dutch has its own UI, but no approved FAQ asset. Cache the actual English catalog.
  const catalogLang: FaqAssetLocale = lang === "nl" ? "en"
    : lang === "pt" && portugueseLocale === "pt-BR" ? "pt-BR" : lang;
  const [progress, setProgress] = useState(0);
  const query = useQuery({
    gcTime: 14 * 24 * 60 * 60 * 1000,
    queryFn: async () => {
      setProgress(5);
      emitRuntimeProgress({ channel: "faq", value: 5 });
      let catalog: FaqCatalog;
      try {
        const response = await fetch(publicAssetPath(`/faq/${catalogLang}.json`), {
          cache: "default",
        });
        catalog = await readCatalog(response, catalogLang, (value) => {
          setProgress(value);
          emitRuntimeProgress({ channel: "faq", value });
        });
      } catch {
        const source = await import(`../../../public/faq/${catalogLang}.json`);
        catalog = toFaqCatalog(source.default, catalogLang);
      }
      setProgress(100);
      emitRuntimeProgress({
        channel: "faq",
        complete: true,
        value: 100,
      });
      return catalog;
    },
    queryKey: queryKeys.publicStatic.faq(catalogLang),
    staleTime: Number.POSITIVE_INFINITY,
  });

  useEffect(() => {
    if (query.data) setProgress(100);
  }, [query.data]);

  return {
    catalogLang,
    // The checked-in English release catalog renders identically in SSR and
    // the first client frame. Locale/cache refresh may replace data afterward.
    catalog: query.data || initialCatalogView,
    error: query.error instanceof Error
      ? query.error.message
      : null,
    loading: query.isLoading,
    progress,
  };
}
