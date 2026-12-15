import React, { useEffect, useState } from "react";
import { avatarCropStyle, type ResolvedAvatar } from "../../lib/avatarPreference";
import { BaseProfileAvatar } from "./BaseProfileAvatar";

function Photo(props: { value: Extract<ResolvedAvatar, { kind: "image" }>; size: number; alt: string; fillPhoto?: boolean }) {
  const [state, setState] = useState<"loading" | "ready" | "error" | "slow">("loading");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (state !== "loading") return;
    const timeout = window.setTimeout(() => setState("slow"), 10_000);
    return () => window.clearTimeout(timeout);
  }, [state]);
  // Keep the pending image alive after a slow load; retry actual failures only
  // on a foreground return or restored connectivity, without polling the API.
  useEffect(() => {
    if (state !== "error" && state !== "slow") return;
    const retry = () => {
      if (document.visibilityState !== "visible") return;
      setState("loading");
      setAttempt((previous) => previous + 1);
    };
    window.addEventListener("online", retry);
    document.addEventListener("visibilitychange", retry);
    return () => {
      window.removeEventListener("online", retry);
      document.removeEventListener("visibilitychange", retry);
    };
  }, [state]);
  const { src, fit } = props.value;
  const fill = fit === "photo" && props.fillPhoto;
  const cropStyle = fit === "photo" ? avatarCropStyle(props.value.crop) : { objectPosition: "center" };
  return (
    <span className="efhc-unified-avatar" style={{ display: "inline-grid", width: fill ? "100%" : props.size, height: fill ? "100%" : props.size, gridTemplate: "minmax(0,1fr) / minmax(0,1fr)", overflow: "hidden", borderRadius: "50%" }}>
      {state !== "ready" ? <span style={{ gridArea: "1 / 1" }}><BaseProfileAvatar systemId="avatar-01" size={props.size} fill={props.fillPhoto} /></span> : null}
      {state !== "error" ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img key={attempt} src={src} alt={props.alt} referrerPolicy="no-referrer" draggable={false}
          className="efhc-profile-avatar-image" data-avatar-fit={fit}
          width={props.size} height={props.size}
          style={{ gridArea: "1 / 1", width: "100%", height: "100%", borderRadius: "50%",
            visibility: state === "ready" ? "visible" : "hidden",
            objectFit: fit === "symbol" ? "contain" : "cover",
            ...cropStyle,
            padding: fit === "symbol" ? "12%" : 0, boxSizing: "border-box" }}
          onLoad={(e) => setState(e.currentTarget.naturalWidth > 0 && e.currentTarget.naturalHeight > 0 ? "ready" : "error")}
          onError={() => setState("error")} />
      ) : null}
    </span>
  );
}
export function UnifiedAvatar(props: { value: ResolvedAvatar; size?: number; alt?: string; attempt?: number; fillPhoto?: boolean }) {
  const size = props.size ?? 28;
  if (props.value.kind === "icon") return <BaseProfileAvatar systemId="avatar-01" size={size} fill={props.fillPhoto} alt={props.alt} />;
  if (props.value.key === "system:avatar-01" || props.value.key === "system:avatar-02") {
    return <BaseProfileAvatar systemId={props.value.key.slice(7)} size={size} fill={props.fillPhoto} alt={props.alt} />;
  }
  return <Photo key={`${props.value.key}:${props.attempt ?? 0}`} value={props.value} size={size} fillPhoto={props.fillPhoto} alt={props.alt ?? ""} />;
}
