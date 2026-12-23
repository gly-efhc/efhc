import {createContext,useContext} from "react";
// Optional read-only presentation flag; the real controls retain their own behaviour.
export const TutorialThemePreviewContext=createContext(false);
export function useTutorialThemePreview(){return useContext(TutorialThemePreviewContext);}

// FAQ must not dispatch the manual tour until the shell and host are ready.
export const TutorialLaunchReadyContext=createContext(false);
export function useTutorialLaunchReady(){return useContext(TutorialLaunchReadyContext);}

// A tour may present a tab without changing real user preferences.
export const TutorialPortfolioPreviewContext=createContext<"active"|"archive"|null>(null);
export function useTutorialPortfolioPreview(){return useContext(TutorialPortfolioPreviewContext);}

export const TutorialNamePreviewContext=createContext(false);
export function useTutorialNamePreview(){return useContext(TutorialNamePreviewContext);}

// Preview only: these presentation flags never change account state or entitlement.
export type TutorialVisualPreview="globalId"|"activ"|"vip"|null;
export const TutorialVisualPreviewContext=createContext<TutorialVisualPreview>(null);
export function useTutorialVisualPreview(){return useContext(TutorialVisualPreviewContext);}
