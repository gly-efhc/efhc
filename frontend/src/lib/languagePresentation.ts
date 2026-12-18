import type { Lang } from "./i18n";

const FLAGS: Record<Lang, string> = {
  ru: "🇷🇺",
  en: "🇺🇸",
  uk: "🇺🇦",
  de: "🇩🇪",
  fr: "🇫🇷",
  es: "🇪🇸",
  it: "🇮🇹",
  tr: "🇹🇷",
  pl: "🇵🇱",
  da: "🇩🇰",
  hi: "🇮🇳",
  id: "🇮🇩",
  sw: "🇰🇪",
  pt: "🇵🇹",
  ko: "🇰🇷",
  ja: "🇯🇵",
  vi: "🇻🇳",
  ms: "🇲🇾",
  th: "🇹🇭",
  fil: "🇵🇭",
};

const APP_ONLY_LOCALE_NAMES: Partial<Record<Lang, string>> = {
  vi: "Tiếng Việt",
  ms: "Bahasa Melayu",
  th: "ภาษาไทย",
  fil: "Filipino",
};

export function languageFlag(lang: Lang): string {
  return FLAGS[lang] || "🏳️";
}

export function languageDisplayName(lang: Lang, translatedName: string): string {
  return APP_ONLY_LOCALE_NAMES[lang] || translatedName;
}

