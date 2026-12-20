import { currentUserDataOwner } from "./userDataCache";

// ISO 3166-1 assigned alpha-2 country and territory codes.
const ASSIGNED = "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW".split(" ");
const assigned = new Set(ASSIGNED);

export function normalizePreferredCountry(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const code = value.trim().toUpperCase();
  return assigned.has(code) ? code : null;
}

export function preferredCountryOptions(locale: string): { code: string; label: string }[] {
  const names = typeof Intl.DisplayNames === "function"
    ? new Intl.DisplayNames([locale], { type: "region" })
    : null;
  const collator = new Intl.Collator(locale);
  return ASSIGNED.map((code) => ({ code, label: names?.of(code) || code }))
    .sort((a, b) => collator.compare(a.label, b.label));
}

export const COUNTRY_HINT_EVENT = "efhc:country-hint";
const hintStorageKey = (owner: string) => `EFHC_COUNTRY_HINT:${owner}`;

export function currentOwnerCountryHint(): string | null {
  if (typeof window === "undefined") return null;
  try {
    const owner = currentUserDataOwner();
    return owner ? normalizePreferredCountry(window.localStorage.getItem(hintStorageKey(owner))) : null;
  } catch {
    return null;
  }
}

export function rememberFirstCountryHint(owner: string, value: unknown): void {
  const code = normalizePreferredCountry(value);
  if (!code || typeof window === "undefined") return;
  try {
    if (currentUserDataOwner() !== owner || currentOwnerCountryHint()) return;
    // Store the first country code only, never an IP address or coordinates.
    window.localStorage.setItem(hintStorageKey(owner), code);
    window.dispatchEvent(new Event(COUNTRY_HINT_EVENT));
  } catch {
    // Optional hint: access to device storage must never break account loading.
  }
}

export function displayCountryPreference(
  saved: string | null | undefined,
  manuallySet: boolean | undefined,
  hint: string | null,
): string {
  return normalizePreferredCountry(saved) || (manuallySet ? "" : normalizePreferredCountry(hint) || "");
}

/** Presentation only: a country never changes the selected base language. */
export function resolvePortugueseUiLocale(
  lang: string, saved: string | null | undefined, manuallySet: boolean | undefined, hint: string | null,
): "pt-PT" | "pt-BR" | null {
  if (lang !== "pt") return null;
  return displayCountryPreference(saved, manuallySet, hint) === "BR" ? "pt-BR" : "pt-PT";
}
