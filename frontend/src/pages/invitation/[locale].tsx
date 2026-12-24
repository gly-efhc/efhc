import React, { useEffect, useState } from "react";
import Head from "next/head";
import { useRouter } from "next/router";
import type { GetStaticPaths, GetStaticProps } from "next";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import copy from "../../features/referral-invite/invitation-copy.json";

type Locale = keyof typeof copy;
type Props = { locale: Locale; publicImage: string; publicVideo: string; configuredBot: string };
const TITLE = "⚡ EFHC — Energy for Humanity Coin";
const MEDIA = "assets/referral-invite/efhc-city-lights.jpg";
const ANIMATION = "assets/referral-invite/efhc-daily-earth.mp4";
const CODE = /^[A-Za-z0-9_-]{4,64}$/;
const BOT = /^[A-Za-z0-9_]{5,32}$/;

export const getStaticPaths: GetStaticPaths = async () => ({
  paths: Object.keys(copy).map(locale => ({ params: { locale } })),
  fallback: false,
});

function secureRoot(raw: string | undefined): URL | null {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    if (url.protocol !== "https:" || url.username || url.password || url.search || url.hash) return null;
    if (!url.pathname.endsWith("/")) url.pathname += "/";
    return url;
  } catch { return null; }
}

export const getStaticProps: GetStaticProps<Props> = async ({ params }) => {
  const locale = params?.locale;
  if (typeof locale !== "string" || !Object.prototype.hasOwnProperty.call(copy, locale)) return { notFound: true };
  let root = secureRoot(process.env.NEXT_PUBLIC_EFHC_INVITATION_ROOT_URL);
  if (process.env.NEXT_PUBLIC_EFHC_INVITATION_ROOT_URL && !root) throw Error("Invalid invitation public root");
  const base = process.env.EFHC_DEMO_BASEPATH ?? "";
  const owner = process.env.GITHUB_REPOSITORY_OWNER ?? "";
  if (!root && process.env.NEXT_PUBLIC_EFHC_PAGES_PREVIEW === "1" &&
      /^[A-Za-z0-9-]+$/.test(owner) && (!base || /^\/[A-Za-z0-9_.-]+$/.test(base))) {
    root = secureRoot("https://" + owner + ".github.io" + base + "/");
  }
  let bot = process.env.NEXT_PUBLIC_EFHC_REFERRAL_BOT_NAME ?? "";
  if (!bot) {
    try {
      let returnUrl = process.env.NEXT_PUBLIC_TWA_RETURN_URL ?? "";
      if (!returnUrl) {
        const configured = readFileSync(join(process.cwd(), "public", "public-runtime-config.js"), "utf8");
        const match = configured.match(/window\.__EFHC_PUBLIC_CONFIG__=Object\.freeze\((\{[^\n]*\})\);/);
        if (match) returnUrl = String(JSON.parse(match[1]).NEXT_PUBLIC_TWA_RETURN_URL ?? "");
      }
      const url = new URL(returnUrl);
      if (url.protocol === "https:" && url.hostname === "t.me") bot = url.pathname.split("/")[1] ?? "";
    } catch { /* fallback to the app's existing referral start transport */ }
  }
  return { props: { locale: locale as Locale, publicImage: root ? new URL(MEDIA, root).href : base + "/" + MEDIA, publicVideo: root ? new URL(ANIMATION, root).href : base + "/" + ANIMATION, configuredBot: BOT.test(bot) ? bot : "" } };
};

export default function PublicInvitation({ locale, publicImage, publicVideo, configuredBot }: Props) {
  const router = useRouter();
  const item = copy[locale];
  const [href, setHref] = useState<string | null>(null);
  const [invalid, setInvalid] = useState(false);
  useEffect(() => {
    const params = new URL(window.location.href).searchParams;
    const code = params.get("code");
    if (!code || !CODE.test(code)) { setHref(null); setInvalid(true); return; }
    // Only the configured bot is allowed to become an external destination.
    const sameBot = BOT.test(configuredBot) && params.get("bot")?.toLowerCase() === configuredBot.toLowerCase();
    const target = sameBot ? new URL("https://t.me/" + configuredBot) : new URL((router.basePath || "") + "/", window.location.origin);
    target.searchParams.set(sameBot ? "start" : "ref", "ref_" + code);
    setInvalid(false);
    setHref(target.href);
  }, [configuredBot, router.basePath]);
  return <>
    <Head>
      <title>{TITLE}</title>
      <meta name="robots" content="noindex,nofollow"/>
      <meta name="referrer" content="no-referrer"/>
      <meta name="description" content={item.body}/>
      <meta property="og:type" content="website"/>
      <meta property="og:title" content={TITLE}/>
      <meta property="og:description" content={item.body+" "+item.invite}/>
      <meta property="og:image" content={publicImage}/>
      <meta property="og:image:type" content="image/jpeg"/>
      <meta property="og:image:width" content="1200"/>
      <meta property="og:image:height" content="628"/>
      <meta property="og:video" content={publicVideo}/>
      <meta property="og:video:type" content="video/mp4"/>
      <meta property="og:video:width" content="1200"/>
      <meta property="og:video:height" content="628"/>
      <meta name="twitter:card" content="summary_large_image"/>
      <meta name="twitter:title" content={TITLE}/>
      <meta name="twitter:description" content={item.body}/>
      <meta name="twitter:image" content={publicImage}/>
    </Head>
    <div lang={locale} data-public-referral-invitation="true" style={{minHeight:"100vh",display:"grid",placeItems:"center",padding:18,background:"#0b0900",color:"#faf6e6",font:"16px/1.55 system-ui,sans-serif"}}>
      <main style={{width:"min(100%,560px)",border:"1px solid #403513",background:"#0b0900",borderRadius:22,overflow:"hidden"}}>
        {/* Public animation; retain the exact static poster for external previews. */}
        <video src={(router.basePath || "")+"/"+ANIMATION} poster={(router.basePath || "")+"/"+MEDIA} width={1200} height={628} aria-label="EFHC" autoPlay muted loop playsInline preload="metadata" style={{display:"block",width:"100%",height:"auto"}}/>
        <section style={{padding:22}}><h1 style={{fontSize:"clamp(20px,5vw,28px)",lineHeight:1.3,margin:"0 0 15px",color:"#ffd453"}}>{TITLE}</h1>
          <p style={{margin:"0 0 14px"}}>{item.body}</p><p>{item.invite}</p>
          <a href={href ?? undefined} aria-disabled={!href} rel="noopener noreferrer" style={{display:"block",textAlign:"center",textDecoration:"none",border:"1px solid #9f873e",color:"#fff6d8",borderRadius:12,padding:13,marginTop:24,opacity:href?1:.5,pointerEvents:href?"auto":"none"}}>{item.action}</a>
          {invalid?<p style={{color:"#c7b7a1",fontSize:".85rem",marginTop:10}}>{item.invalid}</p>:null}
        </section>
      </main>
    </div>
  </>;
}
