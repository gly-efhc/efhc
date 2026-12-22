// Per-language chunks are loaded only when the guide starts. No duplicate FAQ request.
import type { Lang } from "../../lib/i18n";
import type { PortugueseLocale } from "../../hooks/usePortugueseLocale";
export const CHAPTER_KEYS=["tutorial.globalId","tutorial.settings","tutorial.themes","tutorial.balanceDetails","tutorial.panelPurpose","tutorial.tasks","tutorial.referrals","tutorial.myReferrals","tutorial.wallet","tutorial.deposit","tutorial.hub","tutorial.shop","tutorial.activation","tutorial.activ","tutorial.portfolio","tutorial.energy","tutorial.level","tutorial.vip","tutorial.exchange","tutorial.withdraw","tutorial.requests","tutorial.history","tutorial.ranks","tutorial.faqHelp","tutorial.portfolioEmpty","tutorial.myReferralsEmpty","tutorial.requestsEmpty","tutorial.finishAll","tutorial.templates","tutorial.shopOrders","tutorial.title.welcome","tutorial.title.profile","tutorial.title.name","tutorial.title.photo","tutorial.title.globalId","tutorial.title.settings","tutorial.title.themes","tutorial.title.templates","tutorial.title.balance","tutorial.title.balanceDetails","tutorial.title.panelPurpose","tutorial.title.tasks","tutorial.title.referrals","tutorial.title.myReferrals","tutorial.title.wallet","tutorial.title.deposit","tutorial.title.hub","tutorial.title.shop","tutorial.title.shopOrders","tutorial.title.activation","tutorial.title.activ","tutorial.title.portfolio","tutorial.title.energy","tutorial.title.level","tutorial.title.vip","tutorial.title.exchange","tutorial.title.withdraw","tutorial.title.requests","tutorial.title.history","tutorial.title.ranks","tutorial.title.faqHelp","tutorial.title.finish"] as const;
export type ChapterKey=(typeof CHAPTER_KEYS)[number];
export type ChapterDictionary=Record<ChapterKey,string>;
type Edition=Exclude<Lang,"pt">|"pt-PT"|"pt-BR";
const loaders:Record<Edition,()=>Promise<{default:ChapterDictionary}>> = {
"en":()=>import("./chapters/en.json"),
"da":()=>import("./chapters/da.json"),
"nl":()=>import("./chapters/nl.json"),
"fil":()=>import("./chapters/fil.json"),
"fr":()=>import("./chapters/fr.json"),
"de":()=>import("./chapters/de.json"),
"hi":()=>import("./chapters/hi.json"),
"id":()=>import("./chapters/id.json"),
"it":()=>import("./chapters/it.json"),
"ja":()=>import("./chapters/ja.json"),
"ko":()=>import("./chapters/ko.json"),
"ms":()=>import("./chapters/ms.json"),
"pl":()=>import("./chapters/pl.json"),
"pt-PT":()=>import("./chapters/pt-PT.json"),
"pt-BR":()=>import("./chapters/pt-BR.json"),
"ru":()=>import("./chapters/ru.json"),
"es":()=>import("./chapters/es.json"),
"sw":()=>import("./chapters/sw.json"),
"th":()=>import("./chapters/th.json"),
"tr":()=>import("./chapters/tr.json"),
"uk":()=>import("./chapters/uk.json"),
"vi":()=>import("./chapters/vi.json"),
};
export async function loadTutorialChapters(lang:Lang,locale:PortugueseLocale|null|undefined):Promise<ChapterDictionary>{
  const edition=lang==="pt"?(locale==="pt-BR"?"pt-BR":"pt-PT"):lang;
  return (await loaders[edition]()).default;
}
