// Presentation state only: no account privileges, balances or auth credentials.
export const TUTORIAL_VERSION = "opening";
export const TUTORIAL_LAUNCH_EVENT = "efhc:tutorial-launch";
export const TUTORIAL_REGISTRATION_EVENT = "efhc:tutorial-registration";
export const TUTORIAL_STEPS = ["welcome","profile","name","photo","globalId","settings","themes","templates","balance","balanceDetails","panelPurpose","tasks","referrals","myReferrals","wallet","deposit","hub","shop","shopOrders","activation","activ","portfolio","energy","level","vip","exchange","withdraw","requests","history","ranks","faqHelp","finish"] as const;
export type TutorialStep = (typeof TUTORIAL_STEPS)[number];
type Progress = { step: TutorialStep; status: "active" | "finished" | "skipped" };
function key(owner: string) { return "efhc.tutorial." + TUTORIAL_VERSION + "." + owner; }
function eligibleOwner(owner: string) { return /^[0-9]{10}$/.test(owner) && owner !== "0000000000"; }
const sessionProgress = new Map<string, Progress>();
export function readTutorialProgress(owner: string): Progress | null {
  if (!eligibleOwner(owner)) return null;
  try {
    const raw = window.localStorage.getItem(key(owner));
    if (raw) {
      const p = JSON.parse(raw) as {step:string;status:Progress["status"]};
      const step = p.step === "language" ? "balance" : p.step;
      if (TUTORIAL_STEPS.includes(step as TutorialStep) && ["active", "finished", "skipped"].includes(p.status)) return {step:step as TutorialStep,status:p.status};
    }
  } catch { /* Storage may be unavailable. */ }
  return sessionProgress.get(owner) ?? null;
}
export function writeTutorialProgress(owner: string, step: TutorialStep, status: Progress["status"]) {
  if (!eligibleOwner(owner)) return;
  const p = { step, status };
  sessionProgress.set(owner, p);
  try { window.localStorage.setItem(key(owner), JSON.stringify(p)); } catch { /* Session fallback. */ }
}
// Called only after the existing server-attested registration/session boundary.
function noteEligibleTutorialEntry(owner: string) {
  if (!eligibleOwner(owner) || readTutorialProgress(owner)) return;
  writeTutorialProgress(owner, "welcome", "active");
  try { if (typeof window !== "undefined") window.dispatchEvent(new Event(TUTORIAL_REGISTRATION_EVENT)); } catch { /* Optional UI must not interrupt login. */ }
}
export function noteTutorialRegistration(owner: string, accountOutcome: string) {
  if (accountOutcome === "registered") noteEligibleTutorialEntry(owner);
}
// First Mini App session of an account previously created by verified bot /start.
export function noteTutorialFirstEntry(owner: string, serverAttested: boolean) {
  if (serverAttested === true) noteEligibleTutorialEntry(owner);
}
export function launchTutorial() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(TUTORIAL_LAUNCH_EVENT));
}

// Remember the one explicit language selection in this browser session. No account data.
const LANGUAGE_CONFIRMED_KEY = "efhc.tutorial.language-confirmed";
let languageConfirmed = false;
export function hasTutorialLanguageConfirmation() {
  if (languageConfirmed) return true;
  try { return window.sessionStorage.getItem(LANGUAGE_CONFIRMED_KEY) === "1"; } catch { return false; }
}
export function confirmTutorialLanguage() {
  languageConfirmed = true;
  try { window.sessionStorage.setItem(LANGUAGE_CONFIRMED_KEY, "1"); } catch { /* Session memory fallback. */ }
}


// Pre-auth presentation is allowed only for a settled, ownerless non-TEST shell.
export function canStartPreAuthTutorial(
  owner: string | null, authStatus: string, demo: boolean, hasDisplayOwner: boolean,
): boolean {
  return !demo && owner === null && !hasDisplayOwner &&
    (authStatus === "anonymous" || authStatus === "error");
}

// Browser-only marker, deliberately not an owner identity or server privilege.
const GUEST_TUTORIAL_KEY = "efhc.tutorial.guest.completed";
let guestCompleted = false;
export function hasGuestTutorialCompletion(): boolean {
  if (guestCompleted) return true;
  try { return window.localStorage.getItem(GUEST_TUTORIAL_KEY) === "1"; } catch { return false; }
}
export function markGuestTutorialCompletion(): void {
  guestCompleted = true;
  try { window.localStorage.setItem(GUEST_TUTORIAL_KEY, "1"); } catch { /* Session memory fallback. */ }
}
