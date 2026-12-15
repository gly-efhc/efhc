import React from "react";
import { BaseProfileAvatar } from "../profile/BaseProfileAvatar";
import { useT } from "../../hooks/useT";

/** Shared 48px post-entry loading indicator; logo background and ring inherit the active shell accent. */
export function LoadingIndicator({ label }: { label?: string }) {
  const t = useT();
  return (
    <div className="efhc-loading-indicator" role="status" aria-label={label || t("common.loading")}>
      <span className="efhc-loading-indicator-logo" aria-hidden="true"><BaseProfileAvatar systemId="avatar-01" size={34} /></span>
      <svg className="efhc-loading-indicator-ring" viewBox="0 0 48 48" fill="none" aria-hidden="true" focusable="false">
        <circle cx="24" cy="24" r="22.5" stroke="currentColor" strokeOpacity="0.18" strokeWidth="3" />
        <circle cx="24" cy="24" r="22.5" stroke="currentColor" strokeWidth="3" strokeDasharray="96 45.3717" strokeLinecap="round" />
      </svg>
    </div>
  );
}
