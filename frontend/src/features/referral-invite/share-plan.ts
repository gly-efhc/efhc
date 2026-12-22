const CODE = /^[A-Za-z0-9_-]{4,64}$/;
export function referralCodeFromLink(link: string): string | null {
  try {
    const url = new URL(link);
    const start = url.searchParams.get("start");
    if (url.protocol !== "https:" || url.hostname !== "t.me" || url.port || url.username || url.password ||
        !/^\/[A-Za-z0-9_]{5,32}$/.test(url.pathname) || !start?.startsWith("ref_")) return null;
    const code = start.slice(4);
    return CODE.test(code) ? code : null;
  } catch { return null; }
}
export function invitationPreviewUrl(origin: string, basePath: string, locale: string, directLink: string): string {
  const code = referralCodeFromLink(directLink);
  if (!code || !/^[a-z]{2,3}(?:-[A-Z]{2})?$/.test(locale)) return directLink;
  const url = new URL((basePath || "") + "/invitation/" + locale + "/index.html", origin);
  url.searchParams.set("code", code);
  url.searchParams.set("bot",new URL(directLink).pathname.slice(1));
  return url.toString();
}
export function invitationShareUrl(kind: string, link: string, text: string): string {
  const encodedLink = encodeURIComponent(link);
  const encodedText = encodeURIComponent(text);
  if (kind === "telegram") return `https://t.me/share/url?url=${encodedLink}&text=${encodedText}`;
  if (kind === "whatsapp") return `https://wa.me/?text=${encodeURIComponent(text + "\n\n" + link)}`;
  if (kind === "viber") return `viber://forward?text=${encodeURIComponent(text + "\n\n" + link)}`;
  if (kind === "facebook") return `https://www.facebook.com/sharer/sharer.php?u=${encodedLink}`;
  return `https://x.com/intent/tweet?url=${encodedLink}&text=${encodedText}`;
}
