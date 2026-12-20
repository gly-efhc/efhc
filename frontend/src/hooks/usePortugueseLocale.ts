import { createContext, useContext } from "react";

export type PortugueseLocale = "pt-PT" | "pt-BR";

export const PortugueseLocaleContext = createContext<PortugueseLocale | null>(null);

export function usePortugueseLocale(): PortugueseLocale | null {
  return useContext(PortugueseLocaleContext);
}
