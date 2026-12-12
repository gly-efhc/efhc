import React from "react";
import { appBasePath } from "../../lib/appBasePath";
import { useT } from "../../hooks/useT";

/** Shared 48px post-entry loading indicator; original brand asset stays static. */
export function LoadingIndicator({ label }: { label?: string }) {
  const t = useT();
  return (
    <div className="efhc-loading-indicator" role="status" aria-label={label || t("common.loading")}>
      <img className="efhc-loading-indicator-logo" src={`${appBasePath()}/assets/efhc/canon/efhc_logo_canon.svg`} alt="" aria-hidden="true" />
      <svg className="efhc-loading-indicator-ring" viewBox="0 0 48 48" fill="none" aria-hidden="true" focusable="false">
        <circle cx="24" cy="24" r="22.5" stroke="currentColor" strokeOpacity="0.18" strokeWidth="3" />
        <circle cx="24" cy="24" r="22.5" stroke="currentColor" strokeWidth="3" strokeDasharray="96 45.3717" strokeLinecap="round" />
      </svg>
    </div>
  );
}
