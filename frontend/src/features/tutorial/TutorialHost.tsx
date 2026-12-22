import React, { useCallback, useEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { useRouter } from "next/router";
import { CompactLanguagePicker } from "../../components/profile/CompactLanguagePicker";
import { usePortugueseLocale, type PortugueseLocale } from "../../hooks/usePortugueseLocale";
import type { Lang } from "../../lib/i18n";
import { getTelegramInitData } from "../../lib/telegram";
import { tutorialCopy, type TutorialKey } from "./tutorial-copy";
import { readTutorialProgress, writeTutorialProgress, TUTORIAL_STEPS, TUTORIAL_LAUNCH_EVENT, TUTORIAL_REGISTRATION_EVENT, TUTORIAL_PROFILE_SAVED_EVENT, launchTutorial, type TutorialStep } from "./tutorial-state";
import styles from "./tutorial.module.css";

type LanguageChoice = {lang: Lang; portuguese: PortugueseLocale | null};
type Mode = "auto" | "manual" | "signin";
type Guide = {owner: string|null; step: TutorialStep; mode: Mode; language: LanguageChoice};
type Bounds = {left:number;top:number;width:number;height:number};
type Props = {owner:string|null; authStatus:string; ready:boolean; disabled:boolean; demo:boolean; lang:Lang; t:(key:string)=>string; selectLanguage:(lang:Lang, portuguese?:PortugueseLocale)=>void};
const selectors: Partial<Record<TutorialStep,string>> = {
  profile: ".efhc-game-header_profile-avatar-button",
  name: '[data-profile-username-edit-trigger="true"]',
  photo: '[data-profile-avatar-entry="settings"]',
  language: ".source-profile-language-button",
  balance: '[data-balance-scope="global-header"]',
};
function targetFor(step: TutorialStep): HTMLElement|null {
  const selector = selectors[step];
  const target = selector ? document.querySelector<HTMLElement>(selector) : null;
  return target?.getClientRects().length ? target : null;
}
function sameLanguage(a: LanguageChoice, b: LanguageChoice) {
  return a.lang === b.lang && a.portuguese === b.portuguese;
}
export function TutorialLaunchButton({lang}:{lang:Lang}) {
  const portuguese = usePortugueseLocale();
  return <button type="button" className={styles.launch} data-tutorial-launch="faq" onClick={launchTutorial}>
    {tutorialCopy(lang,portuguese,"tutorial.launch")}
  </button>;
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
  const portuguese=usePortugueseLocale();
  const [guide,setGuide]=useState<Guide|null>(null);
  const [bounds,setBounds]=useState<Bounds|null>(null);
  const [bubbleHeight,setBubbleHeight]=useState(220);
  const [viewport,setViewport]=useState({width:0,height:0});
  const [editing,setEditing]=useState<"name"|"photo"|null>(null);
  const [saved,setSaved]=useState(false);
  const [navigating,setNavigating]=useState(false);
  const seen=useRef<string|null>(null);
  const signInSeen=useRef(false);
  const dialog=useRef<HTMLDivElement|null>(null);
  const automaticRoute=router.pathname==="/" || router.pathname==="/app" ||
    (router.pathname==="/web-profile" && router.query.section==="providers");
  const active=guide && guide.owner===props.owner;
  const canShow=Boolean(active && props.ready && !props.disabled && !editing);
  const language=guide?.language ?? {lang:props.lang,portuguese};
  const copy=(key:TutorialKey)=>tutorialCopy(language.lang,language.portuguese,key);
  const currentOwner=useRef(props.owner);
  currentOwner.current=props.owner;
  const currentGuide=useRef(guide);
  currentGuide.current=guide;

  const navigateTo=useCallback(async (step:TutorialStep) => {
    if (["name","photo","language"].includes(step) && (router.pathname!=="/web-profile" || Boolean(router.query.section))) {
      await router.push("/web-profile");
    }
    if (step==="finish" && router.pathname!=="/faq") await router.push("/faq");
  },[router]);
  const start=useCallback(async (mode:Mode, step:TutorialStep="welcome")=>{
    const owner=props.owner;
    const lang={lang:props.lang,portuguese};
    setEditing(null);setSaved(false);setBounds(null);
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
      setGuide(null);setEditing(null);setNavigating(false);setSaved(false);
    }
  },[guide,props.owner]);
  useEffect(()=>{
    if(!editing) return;
    const selector=editing==="name"?'[data-profile-username-inline="true"]':".efhc-profile-avatar-editor";
    let appeared=false;
    const check=()=>{
      const visible=document.querySelector(selector);
      if(visible) appeared=true;
      else if(appeared) setEditing(null);
    };
    const observer=new MutationObserver(check);
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:["class","data-profile-username-inline"]});
    check();
    const timer=window.setTimeout(()=>{if(!appeared)setEditing(null);},1000);
    const onSaved=(event:Event)=>{ if((event as CustomEvent).detail===editing)setSaved(true); };
    window.addEventListener(TUTORIAL_PROFILE_SAVED_EVENT,onSaved);
    return ()=>{observer.disconnect();window.clearTimeout(timer);window.removeEventListener(TUTORIAL_PROFILE_SAVED_EVENT,onSaved);};
  },[editing]);

  // Measurement is scoped to the live tour. Scroll/resize updates are passive.
  useEffect(()=>{
    if(!canShow || !guide || navigating) {setBounds(null);return;}
    let frame=0;
    let scrolled=false;
    const measure=()=>{
      const target=guide.mode==="signin"?null:targetFor(guide.step);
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
    setGuide(null);setEditing(null);setBounds(null);
  }
  async function next(){
    if(!guide||navigating||editing)return;
    if(guide.mode==="signin"){
      close("finished");
      await router.push({pathname:"/web-profile",query:{section:"providers"}}).catch(()=>undefined);
      return;
    }
    const step=TUTORIAL_STEPS[TUTORIAL_STEPS.indexOf(guide.step)+1];
    if(!step){close("finished");return;}
    const owner=guide.owner;
    setNavigating(true);setBounds(null);setSaved(false);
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
  function edit(){
    if(!guide || !props.owner || (guide.step!=="name"&&guide.step!=="photo"))return;
    const target=targetFor(guide.step);
    if(!(target instanceof HTMLButtonElement)||target.disabled)return;
    setEditing(guide.step);setSaved(false);
    // Explicit tutorial action; only the two safe, existing profile editors.
    target.click();
  }
  if(!canShow||!guide||typeof document==="undefined")return null;
  const accent=getComputedStyle(document.querySelector<HTMLElement>('[data-public-shell-route="public"]')??document.documentElement).getPropertyValue("--efhc-ct-accent").trim()||"#6FA9FF";
  const edge=12;
  const width=Math.min(360,Math.max(0,viewport.width-edge*2));
  const above=Boolean(bounds&&bounds.top-bubbleHeight-edge*2>=0);
  const below=Boolean(bounds&&bounds.top+bounds.height+bubbleHeight+edge*2<=viewport.height);
  const top=bounds&&above ? bounds.top-bubbleHeight-edge : bounds&&below ? bounds.top+bounds.height+edge : Math.max(edge,(viewport.height-bubbleHeight)/2);
  const left=bounds?Math.max(edge,Math.min(bounds.left+bounds.width/2-width/2,viewport.width-width-edge)):Math.max(edge,(viewport.width-width)/2);
  const style={ "--tutorial-accent":accent, "--tutorial-pointer":bounds ? `${Math.max(16,Math.min(width-16,bounds.left+bounds.width/2-left))}px` : "50%" } as CSSProperties;
  const bodyKey: TutorialKey=guide.mode==="signin"||(!props.owner&&["name","photo"].includes(guide.step))?"tutorial.signin":`tutorial.${guide.step}` as TutorialKey;
  const showLanguage=guide.step==="welcome"||guide.step==="language";
  const editable=guide.mode!=="signin" && Boolean(props.owner) && !saved && ["name","photo"].includes(guide.step) && Boolean(bounds);
  return createPortal(<div className={styles.backdrop} data-tutorial-active={guide.step} style={style}>
    {bounds?(<div className={styles.highlight} style={bounds} aria-hidden="true"/>):<div className={styles.shade} aria-hidden="true"/>}
    <div ref={dialog} className={styles.bubble} data-placement={bounds&&above?"above":bounds&&below?"below":"center"} role="dialog" aria-modal="true" aria-label={copy("tutorial.launch")} tabIndex={-1}
      style={{width:width||undefined,left:viewport.width?left:edge,top:viewport.height?top:edge,maxHeight:Math.max(100,viewport.height-edge*2)}}>
      <div className={styles.content}><div className={styles.heading}><span>{copy("tutorial.launch")}</span><span aria-hidden="true">{guide.mode==="signin"?"":`${TUTORIAL_STEPS.indexOf(guide.step)+1}/${TUTORIAL_STEPS.length}`}</span></div>
      <p>{copy(bodyKey)}</p>
      {showLanguage?<CompactLanguagePicker profileSurface value={language.lang} label={props.t("profile.language")} getLabel={lang=>props.t(`profile.lang.${lang}`)} onChange={choose}/>:null}
      <div className={styles.actions}>
        {editable?<button type="button" onClick={edit}>{copy("tutorial.edit")}</button>:null}
        <button type="button" disabled={navigating} onClick={()=>void next()}>{guide.step==="finish"?copy("tutorial.close"):copy("tutorial.next")}</button>
        {guide.step!=="finish"?<button type="button" onClick={()=>close("skipped")}>{copy("tutorial.skip")}</button>:null}
      </div></div>
    </div>
  </div>,document.body);
}
