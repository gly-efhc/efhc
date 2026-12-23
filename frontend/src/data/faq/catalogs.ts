import type { FaqCatalog, FaqItem } from "./types";

type Source = {
  language: string;
  sections: { id: string; title: string; items: FaqItem[] }[];
};

// The shared disclosure widgets flatten a single same-title subsection.
export function toFaqCatalog(source: Source, lang: string): FaqCatalog {
  if (source.language !== lang || source.sections.length !== 15 ||
      source.sections.some(section => !section.id || !section.title ||
        !Array.isArray(section.items) || section.items.some(item =>
          !item.id || typeof item.question !== "string" || typeof item.answer !== "string")) ||
      source.sections.reduce((n, section) => n + section.items.length, 0) < 204) {
    throw new Error("FAQ_SCHEMA_INVALID");
  }
  const ids = source.sections.flatMap(section => section.items.map(item => item.id));
  if (new Set(ids).size !== ids.length) throw new Error("FAQ_SCHEMA_INVALID");
  return {
    title: "FAQ",
    sections: source.sections.map(({ id, title, items }) => ({
      id, title, subsections: [{ id, title, items }],
    })),
  };
}
