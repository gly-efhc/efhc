import {createContext,useContext} from "react";
// Optional read-only presentation flag; the real controls retain their own behaviour.
export const TutorialThemePreviewContext=createContext(false);
export function useTutorialThemePreview(){return useContext(TutorialThemePreviewContext);}
