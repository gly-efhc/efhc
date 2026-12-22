import React, { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";
import { useRouter } from "next/router";
import { CompactLanguagePicker } from "../../components/profile/CompactLanguagePicker";
import { usePortugueseLocale, type PortugueseLocale } from "../../hooks/usePortugueseLocale";
import type { Lang } from "../../lib/i18n";
import { getTelegramInitData } from "../../lib/telegram";
import { tutorialCopy, type TutorialKey } from "./tutorial-copy";
import { TUTORIAL_TARGETS } from "./tutorial-route";
import { loadTutorialChapters, type ChapterDictionary, type ChapterKey } from "./tutorial-chapters";
import { readTutorialProgress, writeTutorialProgress, TUTORIAL_STEPS, TUTORIAL_LAUNCH_EVENT, TUTORIAL_REGISTRATION_EVENT, launchTutorial, hasTutorialLanguageConfirmation, confirmTutorialLanguage, type TutorialStep } from "./tutorial-state";
import {RUSSIAN_TUTORIAL_STEPS,RUSSIAN_TUTORIAL_TARGETS,RUSSIAN_TUTORIAL_COPY,readRussianTutorialProgress,writeRussianTutorialProgress,type RussianTutorialStep,type TutorialTarget} from "./tutorial-russian";
import styles from "./tutorial.module.css";
import {useTutorialLaunchReady,type TutorialVisualPreview} from "./presentation-bridge";

type LanguageChoice = {lang: Lang; portuguese: PortugueseLocale | null};
type Mode = "auto" | "manual" | "signin";
type GuideStep=TutorialStep|RussianTutorialStep;
type Guide = {owner: string|null; step: GuideStep; mode: Mode; language: LanguageChoice};
const russian=(guide:Guide|null)=>guide?.mode!=="signin"&&guide?.language.lang==="ru";
function targetForGuide(step:GuideStep, ru:boolean):TutorialTarget{return ru?RUSSIAN_TUTORIAL_TARGETS[step as RussianTutorialStep]:TUTORIAL_TARGETS[step as TutorialStep];}
type Bounds = {left:number;top:number;width:number;height:number;radius?:string};
type Viewport = Bounds;
type Props = {owner:string|null; authStatus:string; ready:boolean; disabled:boolean; demo:boolean; lang:Lang; locale:PortugueseLocale|null; accent:string; onVisualPreview:(preview:TutorialVisualPreview)=>void; onThemePreview:(preview:boolean)=>void; onNamePreview:(preview:boolean)=>void; onPortfolioPreview:(tab:"active"|"archive"|null)=>void; t:(key:string)=>string; selectLanguage:(lang:Lang, portuguese?:PortugueseLocale)=>void};
const usePresentationEffect=typeof window==="undefined"?useEffect:useLayoutEffect;
const openingKeys=new Set<TutorialStep>(["welcome","profile","name","photo","balance"]);
function targetFor(step: GuideStep,ru:boolean): HTMLElement|null {
  const selector = targetForGuide(step,ru).selector;
  for(const part of selector?.split(",")??[]){
    const candidates=document.querySelectorAll<HTMLElement>(part.trim());
    for(const target of Array.from(candidates)){
      const rect=target.getBoundingClientRect();
      if(rect.width>0&&rect.height>0&&getComputedStyle(target).visibility==="visible"&&!target.closest("[hidden],[aria-hidden=true], [inert]"))return target;
    }
  }
  return null;
}
function sameBounds(a:Bounds|null,b:Bounds|null){
  return a===b||Boolean(a&&b&&a.left===b.left&&a.top===b.top&&a.width===b.width&&a.height===b.height&&a.radius===b.radius);
}
function visibleTutorialTargets(selectors:readonly string[]){
  return Array.from(new Set(selectors.flatMap(selector=>Array.from(document.querySelectorAll<HTMLElement>(selector))))).filter(target=>{
    const rect=target.getBoundingClientRect();
    return rect.width>0&&rect.height>0&&getComputedStyle(target).visibility==="visible"&&!target.closest("[hidden],[aria-hidden=true],[inert]");
  });
}
function sameHighlightList(a:Bounds[],b:Bounds[]){return a.length===b.length&&a.every((x,i)=>sameBounds(x,b[i]));}
function maskRadius(bounds:Bounds){
  const raw=bounds.radius?.split(/[ /]/)[0]??"0";
  const n=Number.parseFloat(raw)||0;
  return Math.min(bounds.width/2,bounds.height/2,raw.endsWith("%")?Math.min(bounds.width,bounds.height)*n/100:n);
}
function sameLanguage(a: LanguageChoice, b: LanguageChoice) {
  return a.lang === b.lang && a.portuguese === b.portuguese;
}
export function TutorialLaunchButton({lang,appearance}:{lang:Lang;appearance:"tree"|"index"}) {
  const portuguese = usePortugueseLocale();
  const ready=useTutorialLaunchReady();
  const label=tutorialCopy(lang,portuguese,"tutorial.launch");
  if(appearance==="index") return (
    <button type="button" className="efhc-faq-page-index-row" disabled={!ready} data-tutorial-launch="faq" data-faq-index-position="0" onClick={launchTutorial}>
      <strong>{label}</strong><span aria-hidden="true">›</span>
    </button>
  );
  return <div className="efhc-faq-section-node" data-faq-index-position="0">
    <button type="button" className={styles.treeLaunch} disabled={!ready} data-tutorial-launch="faq" onClick={launchTutorial}><span>{label}</span></button>
  </div>;
}
export function TutorialSignInIntro(props:{lang:Lang; t:(key:string)=>string; selectLanguage:(lang:Lang, locale?:PortugueseLocale)=>void}) {
  const portuguese=usePortugueseLocale();
  const [offerLanguage,setOfferLanguage]=useState(false);
  useEffect(()=>setOfferLanguage(!hasTutorialLanguageConfirmation()),[]);
  if(!offerLanguage)return null;
  return <section className={styles.intro} data-tutorial-signin-intro="true">
    <p>{tutorialCopy(props.lang,portuguese,"tutorial.signin")}</p>
    <CompactLanguagePicker value={props.lang} label={props.t("profile.language")} getLabel={lang=>props.t(`profile.lang.${lang}`)} onChange={(lang,locale)=>{props.selectLanguage(lang,locale);confirmTutorialLanguage();}}/>
  </section>;
}
export function TutorialHost(props: Props) {
  const router=useRouter();
  const portuguese=props.locale;
  const [guide,setGuide]=useState<Guide|null>(null);
  const [bounds,setBounds]=useState<Bounds|null>(null);
  const [highlights,setHighlights]=useState<Bounds[]>([]);
  const [bubbleHeight,setBubbleHeight]=useState(220);
  const [viewport,setViewport]=useState<Viewport>({left:0,top:0,width:0,height:0});
  const [navigating,setNavigating]=useState(false);
  const [failedStep,setFailedStep]=useState<GuideStep|null>(null);
  const [legacyResume,setLegacyResume]=useState<TutorialStep|null>(null);
  const busy=useRef(false);
  const returnFocus=useRef<HTMLElement|null>(null);
  const [pageBlocked,setPageBlocked]=useState(false);
  const [isEmpty,setIsEmpty]=useState(false);
  const [chapterLoad,setChapterLoad]=useState<{edition:string;dictionary:ChapterDictionary}|null>(null);
  const [chapterFailure,setChapterFailure]=useState<string|null>(null);
  const [retryCount,setRetryCount]=useState(0);
  const seen=useRef<string|null>(null);
  const signInSeen=useRef(false);
  const dialog=useRef<HTMLDivElement|null>(null);
  const automaticRoute=router.pathname==="/" || router.pathname==="/app" ||
    (router.pathname==="/web-profile" && router.query.section==="providers");
  const active=guide && guide.owner===props.owner;
  const canShow=Boolean(active && props.ready && !props.disabled && !pageBlocked);
  const language=guide?.language ?? {lang:props.lang,portuguese};
  const ru=Boolean(russian(guide));
  const steps:readonly GuideStep[]=ru?RUSSIAN_TUTORIAL_STEPS:TUTORIAL_STEPS;
  const saved=ru?readRussianTutorialProgress(guide?.owner??null):null;
  const pendingResume=saved?.status==="active"&&saved.step!=="welcome"?saved.step:null;
  const edition=language.lang==="pt"?(language.portuguese??"pt-PT"):language.lang;
  const chapters=chapterLoad?.edition===edition?chapterLoad.dictionary:null;
  const chapterError=chapterFailure===edition;
  const copy=(key:TutorialKey)=>tutorialCopy(language.lang,language.portuguese,key);
  const currentOwner=useRef(props.owner);
  currentOwner.current=props.owner;
  const currentGuide=useRef(guide);
  currentGuide.current=guide;

  const navigateTo=useCallback(async(step:GuideStep,useRussian:boolean)=>{
    const target=targetForGuide(step,useRussian);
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
    setChapterLoad(null);setChapterFailure(null);
    void loadTutorialChapters(guide.language.lang,guide.language.portuguese).then(value=>{if(live)setChapterLoad({edition,dictionary:value});},()=>{if(live)setChapterFailure(edition);});
    return ()=>{live=false;};
  },[Boolean(guide),guide?.mode,guide?.language.lang,guide?.language.portuguese,edition,retryCount]);
  usePresentationEffect(()=>{
    props.onThemePreview(Boolean(canShow&&(guide?.step==="themes"||guide?.step==="templates")));
    props.onNamePreview(Boolean(canShow&&ru&&guide?.step==="name"));
    const visualStep=guide?.step;
    props.onVisualPreview(canShow&&ru&&(visualStep==="globalId"||visualStep==="activ"||visualStep==="vip")?visualStep:null);
    props.onPortfolioPreview(canShow&&ru&&guide?targetForGuide(guide.step,true).portfolio??null:null);
    return ()=>{props.onThemePreview(false);props.onNamePreview(false);props.onPortfolioPreview(null);props.onVisualPreview(null);};
  },[canShow,guide?.step,ru,props.onThemePreview,props.onNamePreview,props.onPortfolioPreview,props.onVisualPreview]);
  const start=useCallback(async (mode:Mode, step:TutorialStep="welcome")=>{
    if(busy.current || currentGuide.current)return;
    busy.current=true;
    const owner=props.owner;
    const lang={lang:props.lang,portuguese};
    returnFocus.current=document.activeElement instanceof HTMLElement?document.activeElement:null;
    setBounds(null);setFailedStep(null);setIsEmpty(false);
    setLegacyResume(step==="welcome"?null:step);
    setGuide({owner,mode,step:"welcome",language:lang});
    setNavigating(true);
    try { await navigateTo("welcome",lang.lang==="ru"&&mode!=="signin"); }
    catch { if(currentOwner.current===owner)setFailedStep("welcome"); }
    finally { busy.current=false;setNavigating(false); }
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
      setGuide(null);setNavigating(false);setFailedStep(null);setBounds(null);
    }
  },[guide,props.owner]);
  // Measurement is scoped to the live tour. Scroll/resize updates are passive.
  useEffect(()=>{
    if(!canShow || !guide) {setBounds(null);setHighlights([]);return;}
    let frame=0;
    let scrolled=false;
    const measure=()=>{
      const target=guide.mode==="signin"||navigating||failedStep?null:targetFor(guide.step,ru);
      const spec=targetForGuide(guide.step,ru);
      const multiple=target&&ru&&spec.selectors?visibleTutorialTargets(spec.selectors):[];
      const probe=spec.emptyProbe;
      if(probe&&!navigating&&!failedStep)setIsEmpty(Boolean(document.querySelector(probe)));
      const vv=window.visualViewport;
      const v={left:vv?.offsetLeft??0,top:vv?.offsetTop??0,width:vv?.width??document.documentElement.clientWidth,height:vv?.height??window.innerHeight};
      setViewport(old=>sameBounds(old,v)?old:v);
      const right=v.left+v.width,bottom=v.top+v.height;
      if(target&&!scrolled) {
        scrolled=true;
        const r=target.getBoundingClientRect();
        const end=ru&&spec.highlightThrough?document.querySelector<HTMLElement>(spec.highlightThrough)?.getBoundingClientRect():null;
        if(multiple.length){
          const last=multiple.reduce((a,b)=>a.getBoundingClientRect().bottom>=b.getBoundingClientRect().bottom?a:b);
          if(last.getBoundingClientRect().bottom>bottom-24)last.scrollIntoView({block:"nearest",inline:"nearest",behavior:"auto"});
          else if(r.top<v.top+16)target.scrollIntoView({block:"nearest",inline:"nearest",behavior:"auto"});
        }else if(r.top<v.top+16||(end?.bottom??r.bottom)>bottom-24) target.scrollIntoView({block:"center",inline:"nearest",behavior:"auto"});
      }
      const r=target?.getBoundingClientRect();
      let next:Bounds|null=null;
      let separate:Bounds[]=[];
      if(multiple.length){
        separate=multiple.flatMap(el=>{
          const rect=el.getBoundingClientRect();
          const left=Math.max(v.left,rect.left),top=Math.max(v.top,rect.top);
          const width=Math.min(right,rect.right)-left,height=Math.min(bottom,rect.bottom)-top;
          return width>0&&height>0?[{left,top,width,height,radius:getComputedStyle(el).borderRadius}]:[];
        });
        if(separate.length){
          const left=Math.min(...separate.map(x=>x.left)),top=Math.min(...separate.map(x=>x.top));
          next={left,top,width:Math.max(...separate.map(x=>x.left+x.width))-left,height:Math.max(...separate.map(x=>x.top+x.height))-top};
        }
      }else if(r&&target){
        const padY=ru?(spec.highlightPaddingY??0):0;
        const through=ru&&spec.highlightThrough?document.querySelector<HTMLElement>(spec.highlightThrough)?.getBoundingClientRect():null;
        const left=Math.max(v.left,Math.min(r.left,through?.left??r.left)),top=Math.max(v.top,Math.min(r.top,through?.top??r.top)-padY);
        const width=Math.min(right,Math.max(r.right,through?.right??r.right))-left,height=Math.min(bottom,Math.max(r.bottom,through?.bottom??r.bottom)+padY)-top;
        const radius=ru?(through?"4px":getComputedStyle(target).borderRadius):"4px";
        if(width>0&&height>0)next={left,top,width,height,radius};
      }
      setHighlights(old=>sameHighlightList(old,separate)?old:separate);
      setBounds(old=>sameBounds(old,next)?old:next);
    };
    const schedule=()=>{window.cancelAnimationFrame(frame);frame=window.requestAnimationFrame(measure);};
    const observer=new MutationObserver(records=>{
      if(records.some(record=>!(record.target instanceof Element?record.target:record.target.parentElement)?.closest("[data-tutorial-active]")))schedule();
    });
    observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:["class","hidden","aria-hidden","data-tutorial-visual-preview","data-active"]});
    window.addEventListener("resize",schedule);
    window.addEventListener("scroll",schedule,true);
    window.visualViewport?.addEventListener("resize",schedule);
    window.visualViewport?.addEventListener("scroll",schedule);
    measure();
    return ()=>{observer.disconnect();window.cancelAnimationFrame(frame);window.removeEventListener("resize",schedule);window.removeEventListener("scroll",schedule,true);window.visualViewport?.removeEventListener("resize",schedule);window.visualViewport?.removeEventListener("scroll",schedule);};
  },[canShow,guide?.step,guide?.mode,ru,navigating,failedStep]);
  useEffect(()=>{
    if(!canShow || !dialog.current) return;
    const element=dialog.current;
    const content=element.querySelector<HTMLElement>("."+styles.content);
    const textArea=element.querySelector<HTMLElement>("."+styles.textArea);
    const measure=()=>{
      const rect=element.getBoundingClientRect();
      const hiddenHeight=textArea?Math.max(0,textArea.scrollHeight-textArea.clientHeight):0;
      setBubbleHeight(rect.height+hiddenHeight);
    };
    const observer=new ResizeObserver(measure);observer.observe(element);if(content)observer.observe(content);if(textArea)observer.observe(textArea);measure();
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
    if(guide?.owner && ru && status==="finished")writeRussianTutorialProgress(guide.owner,"finish","finished");
    if(guide?.owner && (guide.mode==="auto" || readTutorialProgress(guide.owner)?.status==="active"))writeTutorialProgress(guide.owner,ru?(status==="finished"?"finish":"welcome"):guide.step as TutorialStep,status);
    setGuide(null);setBounds(null);setFailedStep(null);
    const previous=returnFocus.current;
    returnFocus.current=null;
    if(previous?.isConnected)window.requestAnimationFrame(()=>previous.focus({preventScroll:true}));
  }
  async function move(step:GuideStep){
    if(!guide||busy.current||navigating)return;
    const owner=guide.owner;
    busy.current=true;setNavigating(true);setBounds(null);setIsEmpty(false);setFailedStep(null);
    try{
      await navigateTo(step,ru);
      if(currentOwner.current!==owner)return;
      if(ru&&step!=="welcome")writeRussianTutorialProgress(owner,step as RussianTutorialStep,"active");
      else if(!ru&&guide.mode==="auto"&&owner)writeTutorialProgress(owner,step as TutorialStep,"active");
      setGuide(current=>current&&current.owner===owner?{...current,step}:current);
    } catch {if(currentOwner.current===owner)setFailedStep(step);}
    finally{busy.current=false;setNavigating(false);}
  }
  async function next(resume=false){
    if(!guide||busy.current||navigating)return;
    if(guide.step==="welcome")confirmTutorialLanguage();
    if(guide.mode==="signin"){
      busy.current=true;setNavigating(true);
      try{
        const ok=await router.push({pathname:"/web-profile",query:{section:"providers"}});
        if(!ok)throw new Error("tutorial-navigation-cancelled");
        close("finished");
      }catch{setFailedStep("welcome");}
      finally{busy.current=false;setNavigating(false);}
      return;
    }
    const step=failedStep??(ru&&resume&&pendingResume?pendingResume:!ru&&guide.step==="welcome"&&legacyResume?legacyResume:steps[steps.indexOf(guide.step)+1]);
    if(!step){close("finished");return;}
    await move(step);
  }
  function back(){
    if(!guide||busy.current||navigating)return;
    const step=steps[steps.indexOf(guide.step)-1];
    if(step)void move(step);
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
  const vTop=viewport.top+edge,vBottom=viewport.top+viewport.height-edge;
  const vLeft=viewport.left+edge,vRight=viewport.left+viewport.width-edge;
  const aboveRoom=bounds?Math.max(0,bounds.top-tail-vTop):0;
  const belowRoom=bounds?Math.max(0,vBottom-bounds.top-bounds.height-tail):0;
  // Large panels and landscape screens may leave no viable side for a bubble.
  // In that case center it without a misleading pointer or clipping controls.
  const placement=bounds&&Math.max(aboveRoom,belowRoom)>=156?(belowRoom>=bubbleHeight?"below":aboveRoom>=bubbleHeight?"above":belowRoom>=aboveRoom?"below":"above"):"center";
  // For separated controls, keep the bubble in the largest intervening gap when possible.
  const gaps:{top:number;bottom:number}[]=[];
  if(highlights.length){
    let cursor=vTop;
    for(const x of [...highlights].sort((a,b)=>a.top-b.top)){
      if(x.top-tail>cursor)gaps.push({top:cursor,bottom:x.top-tail});
      cursor=Math.max(cursor,x.top+x.height+tail);
    }
    if(vBottom>cursor)gaps.push({top:cursor,bottom:vBottom});
  }
  const gap=gaps.sort((a,b)=>(b.bottom-b.top)-(a.bottom-a.top))[0];
  const useGap=Boolean(highlights.length&&placement==="center"&&gap&&gap.bottom-gap.top>=156);
  const maxHeight=Math.max(0,useGap&&gap?gap.bottom-gap.top:placement==="below"?belowRoom:placement==="above"?aboveRoom:vBottom-vTop);
  const actualHeight=Math.min(bubbleHeight,maxHeight);
  const top=useGap&&gap?gap.top+(gap.bottom-gap.top-actualHeight)/2:placement==="above"&&bounds?Math.max(vTop,bounds.top-tail-actualHeight):placement==="below"&&bounds?bounds.top+bounds.height+tail:Math.max(vTop,viewport.top+(viewport.height-actualHeight)/2);
  const left=bounds&&placement!=="center"?Math.max(vLeft,Math.min(bounds.left+bounds.width/2-width/2,vRight-width)):Math.max(vLeft,viewport.left+(viewport.width-width)/2);
  const style={ "--tutorial-accent":accent, "--tutorial-pointer":bounds ? `${Math.max(18,Math.min(width-18,bounds.left+bounds.width/2-left))}px` : "50%" } as CSSProperties;
  const baseCopy=guide.mode==="signin"||openingKeys.has(guide.step as TutorialStep);
  const ruCopy=ru?RUSSIAN_TUTORIAL_COPY.steps[guide.step as RussianTutorialStep]:null;
  const chapterKey:ChapterKey=guide.step==="finish"?"tutorial.finishAll":`tutorial.${guide.step}` as ChapterKey;
  const emptyKeys:Partial<Record<GuideStep,ChapterKey>>={portfolio:"tutorial.portfolioEmpty",myReferrals:"tutorial.myReferralsEmpty",requests:"tutorial.requestsEmpty"};
  const emptyKey=emptyKeys[guide.step];
  const lead=emptyKey&&isEmpty&&chapters?chapters[emptyKey]+" ":"";
  const showLanguage=guide.step==="welcome";
  const body=navigating?copy("tutorial.loading"):failedStep?copy("tutorial.navigationError"):guide.mode==="signin"?copy("tutorial.signin"):ruCopy?ruCopy.body:baseCopy?
    copy(guide.step==="welcome"&&!showLanguage?"tutorial.welcomeReady":`tutorial.${guide.step}` as TutorialKey):
    chapters?lead+chapters[chapterKey]:copy(chapterError?"tutorial.loadError":"tutorial.loading");
  const stepTitle=ruCopy?.title??chapters?.[`tutorial.title.${guide.step}` as ChapterKey]??copy("tutorial.launch");
  const controls=RUSSIAN_TUTORIAL_COPY.controls;
  return createPortal(<div className={styles.backdrop} data-tutorial-active={guide.step} lang={language.lang==="pt"?(language.portuguese??"pt-PT"):language.lang} style={style}
    onClick={event=>{if(!ru||guide.step==="welcome"||navigating||busy.current)return;const target=event.target;if(target instanceof Element&&target.closest("button,input,textarea,select,a,[role=listbox],[contenteditable=true]"))return;void next();}}>
    {bounds&&highlights.length?<>
      <svg className={styles.multiShade} aria-hidden="true">
        <defs><mask id="efhc-tutorial-focus-mask" maskUnits="userSpaceOnUse" x="0" y="0" width="100%" height="100%">
          <rect width="100%" height="100%" fill="white"/>
          {highlights.map((x,i)=><rect key={i} x={x.left} y={x.top} width={x.width} height={x.height} rx={maskRadius(x)} fill="black"/>)}
        </mask></defs>
        <rect width="100%" height="100%" fill="rgba(0,0,0,.62)" mask="url(#efhc-tutorial-focus-mask)"/>
      </svg>
      {highlights.map((x,i)=><div key={i} className={styles.highlight+" "+styles.multiHighlight} data-tutorial-highlight={guide.step} data-tutorial-highlight-part={i} data-outline="frame" aria-hidden="true" style={{left:x.left,top:x.top,width:x.width,height:x.height,borderRadius:x.radius}}/>)}
    </>:bounds&&(ru||placement!=="center")?(<div className={styles.highlight} data-tutorial-highlight={guide.step} data-outline={ru&&targetForGuide(guide.step,true).outline===false?"none":"frame"} style={{left:bounds.left,top:bounds.top,width:bounds.width,height:bounds.height,borderRadius:bounds.radius}} aria-hidden="true"/>):<div className={styles.shade} aria-hidden="true"/>}
    <div ref={dialog} className={styles.bubble} data-placement={placement} role="dialog" aria-modal="true" aria-label={copy("tutorial.launch")} tabIndex={-1}
      style={{width:width||undefined,left:viewport.width?left:edge,top:viewport.height?top:edge,maxHeight:viewport.height?maxHeight:undefined}}>
      <div className={styles.content}><div className={styles.textArea}><div className={styles.heading}><span>{stepTitle}</span><span aria-hidden="true">{guide.mode==="signin"?"":`${steps.indexOf(guide.step)+1}/${steps.length}`}</span></div>
      <p>{body}</p>
      {showLanguage&&!failedStep&&!navigating?<CompactLanguagePicker profileSurface value={language.lang} label={props.t("profile.language")} getLabel={lang=>props.t(`profile.lang.${lang}`)} onChange={choose}/>:null}</div>
      {ru?<div className={guide.step==="welcome"?styles.startActions:styles.guidedActions}>
        {guide.step==="welcome"?<>
          {pendingResume?<button type="button" disabled={navigating} onClick={()=>void next(true)}>{controls.resume}</button>:null}
          <button type="button" className={styles.next} disabled={navigating} onClick={()=>void next()}>{pendingResume?controls.restart:controls.start}</button>
          <button type="button" disabled={navigating} onClick={()=>close("skipped")}>{copy("tutorial.skip")}</button>
        </>:<>
          <button type="button" disabled={navigating} onClick={back}>{controls.back}</button>
          <button type="button" disabled={navigating} onClick={()=>close("skipped")}>{controls.cancel}</button>
          <button type="button" className={styles.next} disabled={navigating} onClick={()=>void next()}>{failedStep?copy("tutorial.retry"):guide.step==="finish"?controls.finish:copy("tutorial.next")}</button>
        </>}
      </div>:<div className={styles.actions}>
        {guide.step!=="finish"?<button type="button" className={styles.skip} disabled={navigating} onClick={()=>close("skipped")}>{copy("tutorial.skip")}</button>:null}
        <button type="button" className={styles.next} disabled={navigating||(!failedStep&&!baseCopy&&!chapters&&!chapterError)} onClick={()=>!failedStep&&chapterError&&!baseCopy?setRetryCount(c=>c+1):void next()}>{failedStep||chapterError&&!baseCopy?copy("tutorial.retry"):guide.step==="finish"?copy("tutorial.close"):copy("tutorial.next")}</button>
      </div>}</div>
    </div>
  </div>,document.body);
}
