// The OWNER-approved Russian 44-step scenario has one shared route and
// presentation. Each effective locale loads only its own independent copy.
import type { Lang } from "../../lib/i18n";
import type { PortugueseLocale } from "../../hooks/usePortugueseLocale";
import { RUSSIAN_TUTORIAL_COPY, type RussianTutorialStep } from "./tutorial-russian";
export type GuidedCopy={
  controls:{start:string;back:string;resume:string;restart:string;cancel:string;finish:string};
  steps:Record<RussianTutorialStep,{title:string;body:string}>;
};
type Edition=Exclude<Lang,"pt">|"pt-PT"|"pt-BR";
const loaders:Record<Exclude<Edition,"ru">,()=>Promise<{default:GuidedCopy}>> = {
  "da":()=>import("./guided-copy/da.json"),
  "de":()=>import("./guided-copy/de.json"),
  "en":()=>import("./guided-copy/en.json"),
  "es":()=>import("./guided-copy/es.json"),
  "fil":()=>import("./guided-copy/fil.json"),
  "fr":()=>import("./guided-copy/fr.json"),
  "hi":()=>import("./guided-copy/hi.json"),
  "id":()=>import("./guided-copy/id.json"),
  "it":()=>import("./guided-copy/it.json"),
  "ja":()=>import("./guided-copy/ja.json"),
  "ko":()=>import("./guided-copy/ko.json"),
  "ms":()=>import("./guided-copy/ms.json"),
  "nl":()=>import("./guided-copy/nl.json"),
  "pl":()=>import("./guided-copy/pl.json"),
  "pt-BR":()=>import("./guided-copy/pt-BR.json"),
  "pt-PT":()=>import("./guided-copy/pt-PT.json"),
  "sw":()=>import("./guided-copy/sw.json"),
  "th":()=>import("./guided-copy/th.json"),
  "tr":()=>import("./guided-copy/tr.json"),
  "uk":()=>import("./guided-copy/uk.json"),
  "vi":()=>import("./guided-copy/vi.json"),
};
export async function loadGuidedCopy(lang:Lang,locale:PortugueseLocale|null|undefined):Promise<GuidedCopy>{
  const edition:Edition=lang==="pt"?(locale==="pt-BR"?"pt-BR":"pt-PT"):lang;
  return edition==="ru"?RUSSIAN_TUTORIAL_COPY:(await loaders[edition]()).default;
}
