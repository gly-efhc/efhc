import React from "react";

export type AppNavIconKind =
  | "energy"
  | "panels"
  | "exchange"
  | "tasks"
  | "referrals"
  | "ranks";

const marks: Record<AppNavIconKind, (ink: string, inset: string) => React.ReactNode> = {
  energy: (ink: string) => (
    <>
      <path d="M11.35 3.05a9 9 0 0 0-3.5 16.94M16 3.93a9 9 0 0 1-3.67 17.02" fill="none" stroke={ink} strokeWidth="1.65" strokeLinecap="round" />
      <path d="M14.9 2.7 5.8 13h4.85l-1.5 8.3 9.1-11h-4.9z" fill={ink} stroke={ink} strokeOpacity=".6" strokeWidth=".48" strokeLinejoin="round" />
      <path d="M14.4 4.05 7.25 12.43h3.49l-1.14 6.04 3.43-6.88h-2.26z" fill="#f6f8ff" opacity=".22" />
    </>
  ),
  panels: (ink: string, inset: string) => (
    <>
      <path d="M5.1 4.4h13.8l2.4 10.2H2.7z" fill={inset} stroke={ink} strokeWidth="1.45" strokeLinejoin="round" />
      <path d="M8.5 4.9 7.6 14.05m4.4-9.15v9.15m3.5-9.15.9 9.15M4.4 7.93h15.2M3.7 11.2h16.6" stroke={ink} strokeWidth="1.02" fill="none" />
      <path d="M10.95 15h2.1v3h2.75c.95 0 1.7.64 1.7 1.52v.45h-11v-.45c0-.88.75-1.52 1.7-1.52h2.75z" fill={ink} />
    </>
  ),
  exchange: (ink: string, inset: string) => (
    <>
      <rect x="3.1" y="3.3" width="17.8" height="17.4" rx="4.35" fill={inset} stroke={ink} strokeWidth="1.55" />
      <path d="M6.7 10.05c0-1.5 1.2-2.35 2.5-2.35h7.6m-2.2-2.08 2.2 2.08-2.2 2.22m2.7 4.03c0 1.5-1.2 2.35-2.5 2.35H7.2m2.2-2.22-2.2 2.22 2.2 2.08" fill="none" stroke={ink} strokeWidth="1.55" strokeLinecap="round" strokeLinejoin="round" />
    </>
  ),
  tasks: (ink: string, inset: string) => (
    <>
      <path d="M8.3 5H6.4A1.9 1.9 0 0 0 4.5 6.9v12a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-12A1.9 1.9 0 0 0 17.6 5h-1.9" fill={inset} stroke={ink} strokeWidth="1.55" strokeLinecap="round" />
      <path fillRule="evenodd" d="M8.1 4.05h1.86a2.05 2.05 0 0 1 4.08 0h1.86v2.43H8.1zM12 3.27a.67.67 0 1 0 0 1.34.67.67 0 0 0 0-1.34z" fill={ink} strokeLinejoin="round" />
      <path d="m7.4 10.6 1.05 1.03 1.65-1.82m2.1 1h4.2m-9 4.55 1.05 1.03 1.65-1.82m2.1 1h4.2" fill="none" stroke={ink} strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round" />
    </>
  ),
  referrals: (ink: string) => (
    <>
      <g fill={ink}>
      <circle cx="5.15" cy="9.6" r="2.08" opacity=".74" />
      <circle cx="18.85" cy="9.6" r="2.08" opacity=".74" />
      <path d="M1.4 17.4c0-2.35 1.58-4 3.75-4 .86 0 1.59.22 2.2.66-1.01 1.11-1.55 2.49-1.55 4.17H2.25c-.5 0-.85-.32-.85-.83Zm21.2 0c0-2.35-1.58-4-3.75-4-.86 0-1.59.22-2.2.66 1.01 1.11 1.55 2.49 1.55 4.17h3.55c.5 0 .85-.32.85-.83Z" opacity=".74" />
      <circle cx="12" cy="8.25" r="3.03" stroke={ink} strokeWidth=".32" />
      <path d="M6.48 18.48c0-3.08 2.31-5.35 5.52-5.35s5.52 2.27 5.52 5.35v.36c0 .72-.58 1.26-1.3 1.26H7.78c-.72 0-1.3-.54-1.3-1.26Z" />
      </g>
    </>
  ),
  ranks: (ink: string) => (
    <>
      <path d="M6.4 6H3.2v1.5c0 2.7 1.67 4.45 4.42 4.85M17.6 6h3.2v1.5c0 2.7-1.67 4.45-4.42 4.85" fill="none" stroke={ink} strokeWidth="1.4" strokeLinecap="round" />
      <path fill={ink} fillRule="evenodd" d="M5.8 3.6h12.4v3.9c0 3.65-2.15 6.53-5.1 7.1v3.1h2.43c.85 0 1.52.67 1.52 1.52v.92H6.95v-.92c0-.85.67-1.52 1.52-1.52h2.43v-3.1c-2.95-.57-5.1-3.45-5.1-7.1V3.6ZM12 5.8l.87 1.8 1.99.29-1.44 1.4.34 1.97-1.76-.93-1.76.93.34-1.97-1.44-1.4 1.99-.29Z" />
      <path d="M5.5 3.85h13" stroke={ink} strokeWidth="1.5" strokeLinecap="round" />
      <path d="M7.45 20.15h9.1" stroke="#ebf2ff" strokeOpacity=".35" strokeWidth=".5" strokeLinecap="round" />
    </>
  ),
};

export function AppNavIcon(props: {
  kind: AppNavIconKind;
  active?: boolean;
  size?: number;
  className?: string;
}) {
  const size = props.size ?? 24;
  // One set of paths for every palette and navigation template; local paint IDs
  // also work if a second panel with the same six icons is mounted.
  const id = `efhc-nav-${React.useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const tone = "var(--efhc-ct-accent, #90a9d3)";
  const active = Boolean(props.active);
  const highlight = active ? `color-mix(in srgb, ${tone} 36%, white)` : "#f2f7ff";
  const shade = active ? `color-mix(in srgb, ${tone} 94%, white)` : "#90a9d3";
  const insetTop = active ? `color-mix(in srgb, ${tone} 27%, #172131)` : "#283850";
  const insetBottom = active ? `color-mix(in srgb, ${tone} 14%, #151b28)` : "#192232";
  const common = {
    width: size,
    height: size,
    viewBox: "0 0 24 24",
    fill: "none",
    xmlns: "http://www.w3.org/2000/svg",
    className: props.className,
    "aria-hidden": true,
    focusable: false,
    "data-app-nav-icon": props.kind,
    "data-nav-icon-system": "rounded-outline-v2",
    "data-nav-icon-finish": "soft-metal",
  } as const;
  return (
    <svg {...common} style={{ stroke: "none" }}>
      <defs>
        <linearGradient id={`${id}-ink`} gradientUnits="userSpaceOnUse" x1="0" y1="2" x2="0" y2="22">
          <stop stopColor={highlight} />
          <stop offset="1" stopColor={shade} />
        </linearGradient>
        <linearGradient id={`${id}-inset`} x1="0" y1="0" x2="0" y2="1">
          <stop stopColor={insetTop} />
          <stop offset="1" stopColor={insetBottom} />
        </linearGradient>
      </defs>
      {marks[props.kind](`url(#${id}-ink)`, `url(#${id}-inset)`)}
    </svg>
  );
}
