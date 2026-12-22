import React, { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { useRouter } from "next/router";
import { CompactLanguagePicker } from "../../components/profile/CompactLanguagePicker";
import { usePortugueseLocale, type PortugueseLocale } from "../../hooks/usePortugueseLocale";
import type { Lang } from "../../lib/i18n";
import { getTelegramInitData } from "../../lib/telegram";
import { tutorialCopy, type TutorialKey } from "./tutorial-copy";
import { TUTORIAL_TARGETS } from "./tutorial-route";
import { loadTutorialChapters, type ChapterDictionary, type ChapterKey } from "./tutorial-chapters";
import { readTutorialProgress, writeTutorialProgress, TUTORIAL_STEPS, TUTORIAL_LAUNCH_EVENT, TUTORIAL_REGISTRATION_EVENT, launchTutorial, type TutorialStep } from "./tutorial-state";
import styles from "./tutorial.module.css";

type LanguageChoice = {lang: Lang; portuguese: PortugueseLocale | null};
type Mode = "auto" | "manual" | "signin";
type Guide = {owner: string|null; step: TutorialStep; mode: Mode; language: LanguageChoice};
type Bounds = {left:number;top:number;width:number;height:number};
type Props = {owner:string|null; authStatus:string; ready:boolean; disabled:boolean; demo:boolean; lang:Lang; locale:PortugueseLocale|null; accent:string; onThemePreview:(preview:boolean)=>void; t:(key:string)=>string; selectLanguage:(lang:Lang, portuguese?:PortugueseLocale)=>void};
const openingKeys=new Set<TutorialStep>(["welcome","profile","name","photo","balance"]);
function targetFor(step: TutorialStep): HTMLElement|null {
  const selector = TUTORIAL_TARGETS[step].selector;
  for(const part of selector?.split(",")??[]){
    const target=document.querySelector<HTMLElement>(part.trim());
    if(target?.getClientRects().length&&getComputedStyle(target).visibility!=="hidden")return target;
  }
  return null;
}
function sameLanguage(a: LanguageChoice, b: LanguageChoice) {
  return a.lang === b.lang && a.portuguese === b.portuguese;
}
export function TutorialLaunchButton({lang,appearance}:{lang:Lang;appearance:"tree"|"index"}) {
  const portuguese = usePortugueseLocale();
  const label=tutorialCopy(lang,portuguese,"tutorial.launch");
  if(appearance==="index") return (
    <button type="button" className="efhc-faq-page-index-row" data-tutorial-launch="faq" data-faq-index-position="0" onClick={launchTutorial}>
      <strong>{label}</strong><span aria-hidden="true">›</span>
    </button>
  );
  return <div className="efhc-faq-section-node" data-faq-index-position="0">
    <button type="button" className={styles.treeLaunch} data-tutorial-launch="faq" onClick={launchTutorial}><span>{label}</span></button>
  </div>;
}
export function TutorialSignInIntro(props:{lang:Lang; t:(key:string)=>string; selectLanguage:(lang:Lang, locale?:PortugueseLocale)=>void}) {
  const portuguese=usePortugueseLocale();
  return <section className={styles.intro} data-tutorial-signin-intro="true">
    <p>{tutorialCopy(props.lang,portuguese,"tutorial.signin")}</p>
    <CompactLanguagePicker value={props.lang} label={props.t("profile.language")} getLabel={lang=>props.t(`profile.lang.${lang}`)} onChange={props.selectLanguage}/>
  </section>;
}
export function TutorialHost(props: Props) {
  const router=useRouter();
  const portuguese=props.locale;
  const [guide,setGuide]=useState<Guide|null>(null);
  const [bounds,setBounds]=useState<Bounds|null>(null);
  const [bubbleHeight,setBubbleHeight]=useState(220);
  const [viewport,setViewport]=useState({width:0,height:0});
  const [navigating,setNavigating]=useState(false);
  const [pageBlocked,setPageBlocked]=useState(false);
  const [hasItems,setHasItems]=useState(false);
  const [chapters,setChapters]=useState<ChapterDictionary|null>(null);
  const [chapterError,setChapterError]=useState(false);
  const [retryCount,setRetryCount]=useState(0);
  const seen=useRef<string|null>(null);
  const signInSeen=useRef(false);
  const dialog=useRef<HTMLDivElement|null>(null);
  const automaticRoute=router.pathname==="/" || router.pathname==="/app" ||
    (router.pathname==="/web-profile" && router.query.section==="providers");
  const active=guide && guide.owner===props.owner;
  const canShow=Boolean(active && props.ready && !props.disabled && !pageBlocked);
  const language=guide?.language ?? {lang:props.lang,portuguese};
  const copy=(key:TutorialKey)=>tutorialCopy(language.lang,language.portuguese,key);
  const currentOwner=useRef(props.owner);
  currentOwner.current=props.owner;
  const currentGuide=useRef(guide);
  currentGuide.current=guide;

  const navigateTo=useCallback(async(step:TutorialStep)=>{
    const target=TUTORIAL_TARGETS[step];
    if(!target.path)return;
    if(router.pathname===target.path&&(target.path!=="/web-profile"||String(router.query.section??"")===String(target.section??"")))return;
    const ok=await router.push(target.section?{pathname:target.path,query:{section:target.section}}:target.path);
    if(!ok)throw new Error("tutorial-navigation-cancelled");
  },[router]);
  useEffect(()=>{
    if(!guide)return;
    const update=()=>{
      const own=Boolean(document.querySelector('[data-user-overlay-blocked="true"], .efhc-shop-checkout-modal, .efhc-shop-wallet-modal'));
      setPageBlocked(own);
    };
    const observer=new MutationObserver(update);
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:["data-user-overlay-blocked"]});
    update();
    return ()=>{observer.disconnect();setPageBlocked(false);};
  },[Boolean(guide)]);
  useEffect(()=>{
    if(!guide || guide.mode==="signin")return;
    let live=true;
    setChapters(null);setChapterError(false);
    void loadTutorialChapters(guide.language.lang,guide.language.portuguese).then(value=>{if(live)setChapters(value);},()=>{if(live)setChapterError(true);});
    return ()=>{live=false;};
  },[Boolean(guide),guide?.mode,guide?.language.lang,guide?.language.portuguese,retryCount]);
  useEffect(()=>{
    props.onThemePreview(Boolean(canShow&&(guide?.step==="themes"||guide?.step==="templates")));
    return ()=>props.onThemePreview(false);
  },[canShow,guide?.step,props.onThemePreview]);
  const start=useCallback(async (mode:Mode, step:TutorialStep="welcome")=>{
    const owner=props.owner;
    const lang={lang:props.lang,portuguese};
    setBounds(null);
    setGuide({owner,mode,step,language:lang});
    setNavigating(true);
    try { await navigateTo(step); } catch { /* Fallback callout will remain usable. */ }
    finally { if(currentOwner.current===owner) setNavigating(false); }
  },[navigateTo,props.owner,props.lang,portuguese]);

  // An accepted registration is the only automatic tour trigger. Restoration,
  // empty accounts and browser-guest identifiers never establish eligibility.
  useEffect(()=>{
    if(!props.ready || props.disabled || !router.isReady || !automaticRoute || !props.owner || props.authStatus!=="authenticated" || guide) return;
    const maybe=()=>{
      if(seen.current===props.owner || currentGuide.current) return;
      const progress=readTutorialProgress(props.owner!);
      if(progress?.status==="active"){
        seen.current=props.owner;
        void start("auto",progress.step);
      }
    };
    maybe();
    window.addEventListener(TUTORIAL_REGISTRATION_EVENT,maybe);
    return ()=>window.removeEventListener(TUTORIAL_REGISTRATION_EVENT,maybe);
  },[automaticRoute,guide,props.ready,props.disabled,props.owner,props.authStatus,router.isReady,start]);
  useEffect(()=>{
    if(!props.ready || props.disabled || props.demo || props.owner || props.authStatus!=="anonymous" || router.pathname!=="/" || !router.isReady ||
      router.asPath.includes("?") || getTelegramInitData() || signInSeen.current || guide) return;
    signInSeen.current=true;
    void start("signin");
  },[props.ready,props.disabled,props.demo,props.owner,props.authStatus,router.pathname,router.isReady,router.asPath,guide,start]);
  useEffect(()=>{
    const launch=()=>{ if(!props.disabled && props.ready) void start("manual"); };
    window.addEventListener(TUTORIAL_LAUNCH_EVENT,launch);
    return ()=>window.removeEventListener(TUTORIAL_LAUNCH_EVENT,launch);
  },[props.disabled,props.ready,start]);
  useEffect(()=>{
    if(guide && guide.owner!==props.owner){
      setGuide(null);setNavigating(false);
    }
  },[guide,props.owner]);
  // Measurement is scoped to the live tour. Scroll/resize updates are passive.
  useEffect(()=>{
    if(!canShow || !guide || navigating) {setBounds(null);return;}
    let frame=0;
    let scrolled=false;
    const measure=()=>{
      const target=guide.mode==="signin"?null:targetFor(guide.step);
      const probe=TUTORIAL_TARGETS[guide.step].emptyProbe;
      if(probe)setHasItems(Boolean(document.querySelector(probe)));
      const width=document.documentElement.clientWidth;
      const height=window.visualViewport?.height ?? window.innerHeight;
      setViewport(old=>old.width===width&&old.height===height?old:{width,height});
      if(target&&!scrolled) {
        scrolled=true;
        const r=target.getBoundingClientRect();
        if(r.top<16||r.bottom>height-24) target.scrollIntoView({block:"center",inline:"nearest",behavior:"auto"});
      }
      const r=target?.getBoundingClientRect();
      const next=r&&r.bottom>0&&r.top<height?{left:Math.max(0,r.left),top:Math.max(0,r.top),width:Math.min(r.width,width-Math.max(0,r.left)),height:Math.min(r.height,height-Math.max(0,r.top))}:null;
      setBounds(old=>JSON.stringify(old)===JSON.stringify(next)?old:next);
    };
    const schedule=()=>{window.cancelAnimationFrame(frame);frame=window.requestAnimationFrame(measure);};
    const observer=new MutationObserver(schedule);
    observer.observe(document.body,{childList:true,subtree:true});
    window.addEventListener("resize",schedule);
    window.addEventListener("scroll",schedule,true);
    window.visualViewport?.addEventListener("resize",schedule);
    measure();
    return ()=>{observer.disconnect();window.cancelAnimationFrame(frame);window.removeEventListener("resize",schedule);window.removeEventListener("scroll",schedule,true);window.visualViewport?.removeEventListener("resize",schedule);};
  },[canShow,guide?.step,guide?.mode,navigating]);
  useEffect(()=>{
    if(!canShow || !dialog.current) return;
    const element=dialog.current;
    const measure=()=>setBubbleHeight(element.getBoundingClientRect().height);
    const observer=new ResizeObserver(measure);observer.observe(element);measure();
    element.focus({preventScroll:true});
    const trap=(event:KeyboardEvent)=>{
      if(event.key!=="Tab")return;
      const nodes=Array.from(element.querySelectorAll<HTMLElement>('button:not([disabled]),select,input,a[href],[tabindex="0"]')).filter(e=>e.getClientRects().length>0);
      if(!nodes.length){event.preventDefault();element.focus();return;}
      const first=nodes[0],last=nodes[nodes.length-1];
      if(event.shiftKey&&(document.activeElement===first||document.activeElement===element)){event.preventDefault();last.focus();}
      else if(!event.shiftKey&&(document.activeElement===last||!element.contains(document.activeElement))){event.preventDefault();first.focus();}
    };
    document.addEventListener("keydown",trap,true);
    return ()=>{observer.disconnect();document.removeEventListener("keydown",trap,true);};
  },[canShow,guide?.step]);

  function close(status:"finished"|"skipped"){
    if(guide?.owner && (guide.mode==="auto" || readTutorialProgress(guide.owner)?.status==="active"))writeTutorialProgress(guide.owner,guide.step,status);
    setGuide(null);setBounds(null);
  }
  async function next(){
    if(!guide||navigating)return;
    if(guide.mode==="signin"){
      close("finished");
      await router.push({pathname:"/web-profile",query:{section:"providers"}}).catch(()=>undefined);
      return;
    }
    const step=TUTORIAL_STEPS[TUTORIAL_STEPS.indexOf(guide.step)+1];
    if(!step){close("finished");return;}
    const owner=guide.owner;
    setNavigating(true);setBounds(null);setHasItems(false);
    try{
      await navigateTo(step);
      if(currentOwner.current!==owner)return;
      if(guide.mode==="auto"&&owner)writeTutorialProgress(owner,step,"active");
      setGuide(current=>current&&current.owner===owner?{...current,step}:current);
    } catch {/* Stay on the current step if navigation fails. */}
    finally{setNavigating(false);}
  }
  function choose(lang:Lang, locale?:PortugueseLocale){
    const chosen={lang,portuguese:locale??null};
    setGuide(current=>current&&!sameLanguage(current.language,chosen)?{...current,language:chosen}:current);
    props.selectLanguage(lang,locale);
  }
  if(!canShow||!guide||typeof document==="undefined")return null;
  const accent=props.accent;
  const edge=12,tail=15;
  const width=Math.min(360,Math.max(0,viewport.width-edge*2));
  const aboveRoom=bounds?Math.max(0,bounds.top-tail-edge):0;
  const belowRoom=bounds?Math.max(0,viewport.height-bounds.top-bounds.height-tail-edge):0;
  // Always put the pointer on the edge facing the real target. If translated
  // copy needs extra height, scroll only the independent callout.
  const placement=bounds?(belowRoom>=bubbleHeight?"below":aboveRoom>=bubbleHeight?"above":belowRoom>=aboveRoom?"below":"above"):"center";
  const maxHeight=placement==="below"?belowRoom:placement==="above"?aboveRoom:viewport.height-edge*2;
  const actualHeight=Math.min(bubbleHeight,Math.max(100,maxHeight));
  const top=placement==="above"&&bounds?Math.max(edge,bounds.top-tail-actualHeight):placement==="below"&&bounds?bounds.top+bounds.height+tail:Math.max(edge,(viewport.height-actualHeight)/2);
  const left=bounds?Math.max(edge,Math.min(bounds.left+bounds.width/2-width/2,viewport.width-width-edge)):Math.max(edge,(viewport.width-width)/2);
  const style={ "--tutorial-accent":accent, "--tutorial-pointer":bounds ? `${Math.max(18,Math.min(width-18,bounds.left+bounds.width/2-left))}px` : "50%" } as CSSProperties;
  const baseCopy=guide.mode==="signin"||openingKeys.has(guide.step);
  const chapterKey:ChapterKey=guide.step==="finish"?"tutorial.finishAll":`tutorial.${guide.step}` as ChapterKey;
  const emptyKeys:Partial<Record<TutorialStep,ChapterKey>>={portfolio:"tutorial.portfolioEmpty",myReferrals:"tutorial.myReferralsEmpty",requests:"tutorial.requestsEmpty"};
  const emptyKey=emptyKeys[guide.step];
  const lead=emptyKey&&!hasItems&&chapters?chapters[emptyKey]+" ":"";
  const body=guide.mode==="signin"?copy("tutorial.signin"):baseCopy?copy(`tutorial.${guide.step}` as TutorialKey):
    chapters?lead+chapters[chapterKey]:props.t(chapterError?"common.load_error":"common.loading");
  const showLanguage=guide.step==="welcome";
  const stepTitle=chapters?.[`tutorial.title.${guide.step}` as ChapterKey]??copy("tutorial.launch");
  return createPortal(<div className={styles.backdrop} data-tutorial-active={guide.step} lang={language.lang==="pt"?(language.portuguese??"pt-PT"):language.lang} style={style}>
    {bounds?(<div className={styles.highlight} style={bounds} aria-hidden="true"/>):<div className={styles.shade} aria-hidden="true"/>}
    <div ref={dialog} className={styles.bubble} data-placement={placement} role="dialog" aria-modal="true" aria-label={copy("tutorial.launch")} tabIndex={-1}
      style={{width:width||undefined,left:viewport.width?left:edge,top:viewport.height?top:edge,maxHeight:Math.max(100,maxHeight)}}>
      <div className={styles.content}><div className={styles.heading}><span>{stepTitle}</span><span aria-hidden="true">{guide.mode==="signin"?"":`${TUTORIAL_STEPS.indexOf(guide.step)+1}/${TUTORIAL_STEPS.length}`}</span></div>
      <p>{body}</p>
      {showLanguage?<CompactLanguagePicker profileSurface value={language.lang} label={props.t("profile.language")} getLabel={lang=>props.t(`profile.lang.${lang}`)} onChange={choose}/>:null}
      <div className={styles.actions}>
        {guide.step!=="finish"?<button type="button" className={styles.skip} onClick={()=>close("skipped")}>{copy("tutorial.skip")}</button>:null}
        <button type="button" className={styles.next} disabled={navigating||(!baseCopy&&!chapters&&!chapterError)} onClick={()=>chapterError&&!baseCopy?setRetryCount(c=>c+1):void next()}>{chapterError&&!baseCopy?props.t("common.refresh"):guide.step==="finish"?copy("tutorial.close"):copy("tutorial.next")}</button>
      </div></div>
    </div>
  </div>,document.body);
}
