import { z } from "zod";
import copy from "./invitation-copy.json";
import { apiRequest } from "../../lib/api";
import { getAuthSessionRevision } from "../../lib/auth-session";
import { getTelegramWebApp, openTelegramLink } from "../../lib/telegram";
import { invitationShareUrl, referralCodeFromLink } from "./share-plan";
export { invitationPreviewUrl, invitationShareUrl } from "./share-plan";

export type InvitationLocale = keyof typeof copy;
export const INVITATION_TITLE = "⚡ EFHC — Energy for Humanity Coin";
export function invitationLocale(lang: string, portuguese: string | null): InvitationLocale {
  const choice = lang === "pt" ? (portuguese ?? "pt-PT") : lang;
  return Object.prototype.hasOwnProperty.call(copy, choice) ? choice as InvitationLocale : "en";
}
export function invitationText(locale: InvitationLocale): string {
  const item = copy[locale];
  return [INVITATION_TITLE, item.body, item.invite].join("\n\n");
}
const preparedSchema = z.object({ message_id: z.string().min(1).max(256), expires_at: z.number().int().positive() });
export async function shareTelegramInvitation(locale: InvitationLocale, directLink: string): Promise<void> {
  if (!referralCodeFromLink(directLink)) return;
  const webApp = getTelegramWebApp();
  const fallback = () => {
    const url = invitationShareUrl("telegram", directLink, invitationText(locale));
    try { if (typeof webApp?.openTelegramLink === "function") { webApp.openTelegramLink(url); return; } } catch { /* external fallback */ }
    openTelegramLink(url);
  };
  if (typeof webApp?.shareMessage !== "function" || (typeof webApp.isVersionAtLeast === "function" && !webApp.isVersionAtLeast("8.0"))) {
    fallback(); return;
  }
  const revision = getAuthSessionRevision();
  let prepared: z.infer<typeof preparedSchema>;
  try {
    prepared = preparedSchema.parse(await apiRequest("/auth/telegram/referral-invitation", "POST", { body: { locale } }));
  } catch {
    // No automatic publication and no use of a changed owner's link.
    if (getAuthSessionRevision() === revision) fallback();
    return;
  }
  if (getAuthSessionRevision() !== revision) return;
  if (prepared.expires_at <= Math.floor(Date.now() / 1000)) { fallback(); return; }
  try {
    // The native dialog lets the person choose the destination; cancellation
    // never triggers another share or sends an invitation on their behalf.
    webApp.shareMessage(prepared.message_id, () => {});
  } catch { fallback(); }
}
