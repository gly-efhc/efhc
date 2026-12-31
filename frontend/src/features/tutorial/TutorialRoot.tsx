import React,{useState,type ReactNode} from "react";
import {useAuthOwnerGlobalId,useAuthSessionController} from "../../auth/AuthSessionProvider";
import {currentDemoSessionScope,isDemoBackendMode,isDemoGuestSession} from "../../demo/session";
import {getColorThemeDefinition} from "../../lib/colorThemeRegistry";
import type {UserSettings} from "../../lib/settings";
import type {Lang} from "../../lib/i18n";
import type {PortugueseLocale} from "../../hooks/usePortugueseLocale";
import {TutorialThemePreviewContext,TutorialLaunchReadyContext,TutorialPortfolioPreviewContext,TutorialNamePreviewContext,TutorialVisualPreviewContext,type TutorialVisualPreview} from "./presentation-bridge";
import {TutorialHost} from "./TutorialHost";

type Props={children:ReactNode;ready:boolean;disabled:boolean;settings:UserSettings;lang:Lang;locale:PortugueseLocale|null;t:(key:string)=>string;selectLanguage:(lang:Lang,locale?:PortugueseLocale)=>void};
export function TutorialRoot(props:Props){
  const auth=useAuthSessionController();
  const displayOwner=useAuthOwnerGlobalId();
  const [visualPreview,setVisualPreview]=useState<TutorialVisualPreview>(null);
  const [themePreview,setThemePreview]=useState(false);
  const [namePreview,setNamePreview]=useState(false);
  const [portfolioPreview,setPortfolioPreview]=useState<"active"|"archive"|null>(null);
  const owner=auth.status==="authenticated"&&auth.context&&!isDemoGuestSession()&&!/guest|visual/i.test(auth.context.provider||"")?auth.context.global_id:null;
  return <TutorialLaunchReadyContext.Provider value={props.ready&&!props.disabled}><TutorialThemePreviewContext.Provider value={themePreview&&!props.disabled}>
    <TutorialPortfolioPreviewContext.Provider value={props.disabled?null:portfolioPreview}><TutorialNamePreviewContext.Provider value={namePreview&&!props.disabled}>
    <TutorialVisualPreviewContext.Provider value={props.disabled?null:visualPreview}>
    {props.children}
    <TutorialHost owner={owner} authStatus={auth.status} hasDisplayOwner={displayOwner!==null} ready={props.ready} disabled={props.disabled}
      demo={isDemoBackendMode()} guest={auth.status==="authenticated"&&currentDemoSessionScope()==="guest"} lang={props.lang} locale={props.locale} t={props.t}
      accent={getColorThemeDefinition(props.settings.color_theme_id).accent}
      onThemePreview={setThemePreview} onNamePreview={setNamePreview} onPortfolioPreview={setPortfolioPreview} onVisualPreview={setVisualPreview} selectLanguage={props.selectLanguage}/>
    </TutorialVisualPreviewContext.Provider></TutorialNamePreviewContext.Provider></TutorialPortfolioPreviewContext.Provider>
  </TutorialThemePreviewContext.Provider></TutorialLaunchReadyContext.Provider>;
}
