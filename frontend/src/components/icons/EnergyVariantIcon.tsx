import React from "react";
import { energyDisplayProjectionWindowMs, energyElapsedSinceSnapshotMs } from "../../lib/energyProjection";

export const EnergyGenerationFlowContext = React.createContext<{
  active: boolean;
  serverNowIso: string | null;
  nearestExpiryIso: string | null;
  receiptMs: number | null;
} | null>(null);

/** OWNER 0548: the only Energy glyph, CT-coloured by its EI-07 container. */
function EnergyFlowHighlight(props: { source: NonNullable<React.ContextType<typeof EnergyGenerationFlowContext>> }) {
  const id = React.useId().replace(/:/g, "");
  const clip = "efhc-energy-flow-clip-" + id;
  const gradient = "efhc-energy-flow-light-" + id;
  const [visible, setVisible] = React.useState(false);

  React.useEffect(() => {
    let expiry: ReturnType<typeof setTimeout> | undefined;
    const update = () => {
      if (expiry !== undefined) clearTimeout(expiry);
      const windowMs = energyDisplayProjectionWindowMs(props.source.serverNowIso, props.source.nearestExpiryIso);
      const elapsedMs = energyElapsedSinceSnapshotMs(props.source.serverNowIso, props.source.receiptMs, Date.now());
      const remainingMs = Math.max(0, windowMs - elapsedMs);
      const active = document.visibilityState === "visible" && remainingMs > 0;
      setVisible(active);
      // One expiry notification, not a second generation ticker.
      if (active && Number.isFinite(remainingMs)) {
        expiry = setTimeout(update, Math.min(remainingMs + 1, 2147483647));
      }
    };
    update();
    document.addEventListener("visibilitychange", update);
    return () => {
      if (expiry !== undefined) clearTimeout(expiry);
      document.removeEventListener("visibilitychange", update);
    };
  }, [props.source]);

  return (
    <g data-energy-flow-visible={visible ? "true" : "false"} pointerEvents="none">
      <defs>
        <clipPath id={clip}>
          <path d="m13 4.5-5 7.4h3.4l-.6 7.6 5.2-7.5h-3.5l.5-7.5Z" />
        </clipPath>
        <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#f2f8ff" stopOpacity="0" />
          <stop offset=".33" stopColor="#f2f8ff" stopOpacity="0" />
          <stop offset=".5" stopColor="#f2f8ff" stopOpacity=".68" />
          <stop offset=".67" stopColor="#f2f8ff" stopOpacity="0" />
          <stop offset="1" stopColor="#f2f8ff" stopOpacity="0" />
        </linearGradient>
      </defs>
      <g clipPath={`url(#${clip})`}>
        <rect className="efhc-energy-flow-sweep" x="0" y="0" width="24" height="24"
          fill={`url(#${gradient})`} opacity="0" />
      </g>
    </g>
  );
}

export function EnergyVariantIcon(props: { variant?: string; size?: number }) {
  const size = props.size || 28;
  const flow = React.useContext(EnergyGenerationFlowContext);
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="m13 4.5-5 7.4h3.4l-.6 7.6 5.2-7.5h-3.5l.5-7.5Z" fill="currentColor" />
      {flow?.active && <EnergyFlowHighlight source={flow} />}
    </svg>
  );
}
