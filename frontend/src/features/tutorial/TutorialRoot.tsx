import React,{useState,type ReactNode} from "react";
import {useAuthSessionController} from "../../auth/AuthSessionProvider";
import {isDemoBackendMode,isDemoGuestSession} from "../../demo/session";
import {getColorThemeDefinition} from "../../lib/colorThemeRegistry";
import type {UserSettings} from "../../lib/settings";
import type {Lang} from "../../lib/i18n";
import type {PortugueseLocale} from "../../hooks/usePortugueseLocale";
import {TutorialThemePreviewContext,TutorialLaunchReadyContext} from "./presentation-bridge";
import {TutorialHost} from "./TutorialHost";

type Props={children:ReactNode;ready:boolean;disabled:boolean;settings:UserSettings;lang:Lang;locale:PortugueseLocale|null;t:(key:string)=>string;selectLanguage:(lang:Lang,locale?:PortugueseLocale)=>void};
export function TutorialRoot(props:Props){
  const auth=useAuthSessionController();
  const [themePreview,setThemePreview]=useState(false);
  const owner=auth.status==="authenticated"&&auth.context&&!isDemoGuestSession()&&!/guest|visual/i.test(auth.context.provider||"")?auth.context.global_id:null;
  return <TutorialLaunchReadyContext.Provider value={props.ready&&!props.disabled}><TutorialThemePreviewContext.Provider value={themePreview&&!props.disabled}>
    {props.children}
    <TutorialHost owner={owner} authStatus={auth.status} ready={props.ready} disabled={props.disabled}
      demo={isDemoBackendMode()} lang={props.lang} locale={props.locale} t={props.t}
      accent={getColorThemeDefinition(props.settings.color_theme_id).accent}
      onThemePreview={setThemePreview} selectLanguage={props.selectLanguage}/>
  </TutorialThemePreviewContext.Provider></TutorialLaunchReadyContext.Provider>;
}
