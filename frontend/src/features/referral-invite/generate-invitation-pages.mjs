import { mkdir, readFile, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { join } from "node:path";

const publicRoot = fileURLToPath(new URL("../../../public/", import.meta.url));
const copy = JSON.parse(await readFile(new URL("./invitation-copy.json", import.meta.url), "utf8"));
const title = "⚡ EFHC — Energy for Humanity Coin";
const imagePath = "assets/referral-invite/efhc-city-lights.jpg";
const esc = (v) => String(v).replace(/[&<>"']/g, c => ({ "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;" }[c]));
const secureRoot = (raw) => {
  try {
    const u = new URL(raw);
    if (u.protocol !== "https:" || u.username || u.password || u.search || u.hash) return null;
    if (!u.pathname.endsWith("/")) u.pathname += "/";
    return u;
  } catch { return null; }
};
// Build-time deployment origin only. Never embed a fixed TEST URL in release source.
let root = secureRoot(process.env.NEXT_PUBLIC_EFHC_INVITATION_ROOT_URL);
if (process.env.NEXT_PUBLIC_EFHC_INVITATION_ROOT_URL && !root) throw new Error("Invalid invitation public root");
if (!root && process.env.NEXT_PUBLIC_EFHC_PAGES_PREVIEW === "1") {
  const owner = process.env.GITHUB_REPOSITORY_OWNER || "";
  const path = process.env.EFHC_DEMO_BASEPATH || "";
  if (/^[A-Za-z0-9-]+$/.test(owner) && (!path || /^\/[A-Za-z0-9_.-]+$/.test(path))) root = secureRoot("https://" + owner + ".github.io" + path + "/");
}
let bot = process.env.NEXT_PUBLIC_EFHC_REFERRAL_BOT_NAME || "";
if (!bot) {
  try {
    let returnUrl=process.env.NEXT_PUBLIC_TWA_RETURN_URL || "";
    if(!returnUrl) {
      try {
        const configured=await readFile(join(publicRoot,"public-runtime-config.js"),"utf8");
        const match=configured.match(/window\.__EFHC_PUBLIC_CONFIG__=Object\.freeze\((\{[^\n]*\})\);/);
        if(match) returnUrl=String(JSON.parse(match[1]).NEXT_PUBLIC_TWA_RETURN_URL || "");
      } catch { /* non-Pages builds use the environment */ }
    }
    const u = new URL(returnUrl);
    if (u.protocol === "https:" && u.hostname === "t.me") bot = u.pathname.split("/")[1] ?? "";
  } catch { /* The fallback opens the app's existing ref transport. */ }
}
if (!/^[A-Za-z0-9_]{5,32}$/.test(bot)) bot = "";
const image = root ? new URL(imagePath, root).href : "../../" + imagePath;
const output = join(publicRoot, "invitation");
await mkdir(output,{recursive:true});
for (const [locale, item] of Object.entries(copy)) {
  if (!/^[A-Za-z-]+$/.test(locale)) throw new Error("Invalid invitation locale");
  const folder = join(output, locale);
  await mkdir(folder,{recursive:true});
  const html = `<!doctype html>
<html lang="${esc(locale)}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><meta name="referrer" content="no-referrer">
<title>${esc(title)}</title>
<meta name="description" content="${esc(item.body)}">
<meta property="og:type" content="website"><meta property="og:title" content="${esc(title)}">
<meta property="og:description" content="${esc(item.body+" "+item.invite)}">
<meta property="og:image" content="${esc(image)}"><meta property="og:image:type" content="image/jpeg">
<meta property="og:image:width" content="1200"><meta property="og:image:height" content="628">
<meta name="twitter:card" content="summary_large_image"><meta name="twitter:title" content="${esc(title)}">
<meta name="twitter:description" content="${esc(item.body)}"><meta name="twitter:image" content="${esc(image)}">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'self'; img-src 'self' https:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<style>html{color-scheme:dark}*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:18px;background:#0b0900;color:#faf6e6;font:16px/1.55 system-ui,sans-serif}main{width:min(100%,560px);border:1px solid #403513;background:#0b0900;border-radius:22px;overflow:hidden}img{width:100%;height:auto;display:block}section{padding:22px}h1{font-size:clamp(20px,5vw,28px);line-height:1.3;margin:0 0 15px;color:#ffd453}p{margin:0 0 14px}a{display:block;text-align:center;text-decoration:none;border:1px solid #9f873e;color:#fff6d8;border-radius:12px;padding:13px;margin-top:24px}a[aria-disabled=true]{opacity:.5;pointer-events:none}#invalid{color:#c7b7a1;font-size:.85rem;margin-top:10px}</style>
</head><body><main><img src="../../${imagePath}" width="1200" height="628" alt="EFHC">
<section><h1>${esc(title)}</h1><p>${esc(item.body)}</p><p>${esc(item.invite)}</p>
<a id="start" data-bot="${esc(bot)}" aria-disabled="true" rel="noopener noreferrer">${esc(item.action)}</a>
<p id="invalid" hidden>${esc(item.invalid)}</p></section></main>
<script src="../launch.js" defer></script></body></html>\n`;
  // The generated HTML never includes a referral code. The actual shared URL
  // retains its code; do not use a common og:url that could collapse referrals.
  await writeFile(join(folder,"index.html"),html);
}
console.log("EFHC invitation previews built:",Object.keys(copy).length,root?"absolute image URL":"local relative preview (set NEXT_PUBLIC_EFHC_INVITATION_ROOT_URL for public sharing)");
